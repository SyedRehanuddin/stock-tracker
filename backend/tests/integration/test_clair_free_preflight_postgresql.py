"""Guarded, synthetic Free-plan one-shots. No account access or native IO."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select, update, text
from sqlalchemy.exc import ProgrammingError, IntegrityError
from sqlalchemy.orm import Session

from backend.app.quotas.usd import ClairFreeSingleRequest
from backend.app.quotas.models import ProviderQuotaWindow as Window
from backend.app.quotas.service import QuotaLedger, QuotaDenied
from backend.app.real_checks.service import JobDenied
from backend.tests.integration.test_clair_one_shot_postgresql import (
    shot, consent, execute, amazon, watch, quota, usd_wire, local_database_only,
    response, attempts)
from backend.tests.integration.test_clair_usd_postgresql import controlled_usd
from backend.tests.integration.test_real_check_jobs_postgresql import work

pytestmark=pytest.mark.db_integration


def free_policy(q):
    return ClairFreeSingleRequest(verified_at=q.policy.verified_at,
        expires_at=q.policy.verified_at+timedelta(minutes=6),
        estimated_remaining_usd='0.99', request_cost_usd='0.0115', evidence_id=uuid4(),
        free_plan_verified=True, no_card_verified=True, exhaustion_stops_verified=True)


@pytest.fixture
def free_shot(monkeypatch, request):
    from backend.tests.integration import test_clair_one_shot_postgresql as setup
    monkeypatch.setattr(setup,'usd_policy',free_policy)
    return request.getfixturevalue('shot')


@pytest.mark.parametrize('balance', ['0.9885','0.977','0.001','0'])
def test_estimated_free_request_persists_once_without_resuming_or_renewing(free_shot, usd_wire, balance):
    from backend.app.database import models as db
    w=free_shot;job=w.approve();consent(w,job);claim=w.jobs.claim_one_shot(job)
    assert claim
    usd_wire[0]=('X-Balance-Remaining-USD',balance)
    assert execute(w,claim,response(w,w.stream)).status=='PERSISTED'
    assert attempts(w)[0].availability=='AVAILABLE'
    debit=w.quota.ledger.reserve('clair',claim.request_id)
    assert debit.units==11500 and debit.state=='CHARGED'
    assert w.quota.ledger.balance('clair').remaining==0
    assert execute(w,claim,response(w,w.stream)).status=='NOT_DISPATCHED'
    with pytest.raises(JobDenied,match='SINGLE_REQUEST'):w.approve()
    with pytest.raises(QuotaDenied,match='SINGLE_REQUEST'):w.quota.ledger.reserve('clair',uuid4())
    with Session(w.databases.application) as s:
        sub=s.get(db.UserSubscription,w.sub)
        assert sub.status=='PAUSED' and sub.next_check_at==w.due
        window=s.get(Window,debit.window_id)
        assert window.evidence_mode=='FREE_SINGLE_ESTIMATE' and window.verified_remaining==990000


@pytest.mark.parametrize('failure', [429,504,'missing','cost','duplicate','too_high'])
def test_free_failure_retains_full_uncertainty_and_never_replays(free_shot, usd_wire, failure):
    from backend.app.providers.amazon.transport import HTTPResponse
    w=free_shot;job=w.approve();consent(w,job);claim=w.jobs.claim_one_shot(job)
    raw=response(w,w.stream)
    if isinstance(failure,int):raw=HTTPResponse(b'{}',status=failure)
    elif failure=='missing':usd_wire.pop(0)
    elif failure=='cost':usd_wire[1]=('X-Request-Cost-USD','0.0116')
    elif failure=='duplicate':usd_wire.append(usd_wire[0])
    else:usd_wire[0]=('X-Balance-Remaining-USD','0.99')
    assert execute(w,claim,raw).status=='PERSISTED'
    assert attempts(w)[0].availability=='UNKNOWN'
    assert w.quota.ledger.reserve('clair',claim.request_id).state=='UNCERTAIN'
    assert w.quota.ledger.balance('clair').used==11500
    assert execute(w,claim,raw).status=='NOT_DISPATCHED'
    with pytest.raises(QuotaDenied):w.quota.ledger.provider_preflight('clair')


def test_free_canceled_or_released_attempt_does_not_authorize_another(free_shot):
    w=free_shot;job=w.approve();consent(w,job);claim=w.jobs.claim_one_shot(job)
    first=w.quota.ledger.reserve('clair',claim.request_id)
    assert w.quota.ledger.settle('clair',claim.request_id,'RELEASED',not_sent=True).state=='RELEASED'
    consent(w,job,enabled=False)
    with pytest.raises(JobDenied):w.approve()
    with pytest.raises(QuotaDenied,match='SINGLE_REQUEST'):w.quota.ledger.reserve('clair',uuid4())
    assert w.quota.ledger.reserve('clair',claim.request_id).id==first.id


def test_free_cross_worker_reservation_cannot_duplicate_attempt(quota):
    q=quota;q.provision(free_policy(q))
    def reserve(_):
        try:
            with QuotaLedger(q.databases.app_target) as ledger:return ledger.reserve('clair',uuid4())
        except QuotaDenied:return None
    with ThreadPoolExecutor(max_workers=5) as pool:rows=list(pool.map(reserve,range(7)))
    assert sum(r is not None for r in rows)==1
    assert q.ledger.balance('clair').used==11500


def test_free_evidence_mode_is_immutable_and_database_rejects_expansion(quota):
    q=quota;window=q.provision(free_policy(q))
    with pytest.raises(ProgrammingError):
        with q.databases.application.begin() as c:
            c.execute(update(Window).where(Window.id==window).values(evidence_mode='EXACT_ACCOUNT'))
    for values in ({'cap':23000},{'unit_cost':12000,'cap':12000}, {'provider_id':'amazon-scraper-api'}):
        with pytest.raises(IntegrityError):
            with q.databases.migration.begin() as c:c.execute(update(Window).where(Window.id==window).values(**values))


def test_free_unknown_reset_does_not_extend_local_expiry(quota):
    # Local lifetime alone expires: no inference from a monthly provider reset.
    q=quota;window=q.provision(free_policy(q))
    with q.databases.migration.begin() as c:
        c.execute(text("UPDATE stocktracker.provider_quota_windows SET starts_at=starts_at-interval '1 hour', verified_at=verified_at-interval '1 hour', ends_at=ends_at-interval '1 hour', verified_until=verified_until-interval '1 hour' WHERE id=:id"),{'id':window})
    with pytest.raises(QuotaDenied):q.ledger.reserve('clair',uuid4())


@pytest.fixture
def free_controlled(monkeypatch,request):
    from backend.tests.integration import test_clair_usd_postgresql as setup
    monkeypatch.setattr(setup,'usd_policy',lambda q,**changes:free_policy(q))
    return request.getfixturevalue('controlled_usd')


def test_free_window_cannot_dispatch_generic_or_recurring_fixture_jobs(free_controlled,monkeypatch):
    from backend.tests.integration.test_provider_execution_postgresql import ready, execute
    from backend.app.providers.amazon.production import ClairCredentialSource
    w=free_controlled;stream,_,_,_,claim=ready(w)
    assert claim
    def forbidden(*args):pytest.fail('Generic Free-plan job reached credential source')
    monkeypatch.setattr(ClairCredentialSource,'resolve',forbidden)
    assert execute(w,claim,response(w,stream)).status=='NOT_DISPATCHED'
    assert not attempts(w) and w.quota.ledger.balance('clair').used==0


def test_free_authorization_can_bind_only_one_job_even_before_dispatch(free_shot):
    from dataclasses import replace
    from backend.app.real_checks.one_shot import OneShotApproval,authorize_one_shot
    from backend.app.real_checks.one_shot_models import ClairOneShotAuthorization
    from backend.app.database import models as db
    from sqlalchemy import func
    w=free_shot;first=w.approve()
    added=w.watch.call('post','/api/watchlist/amazon',json={'input':'B0DRD8D59Z','country':'in','pin':'700001'})
    assert added.status_code==201
    from uuid import UUID
    with Session(w.databases.application) as s:
        binding=s.get(ClairOneShotAuthorization,first)
        sub=s.get(db.UserSubscription,UUID(added.json()['subscription_id']))
        stream=s.scalar(select(db.ObservationStream.id).where(db.ObservationStream.product_id==sub.product_id))
        now=s.scalar(select(func.clock_timestamp()))
        args=OneShotApproval(w.watch.users[0],sub.id,stream,uuid4(),binding.window_id,
            binding.approval_revision,uuid4(),now+timedelta(minutes=4))
    with pytest.raises(JobDenied,match='SINGLE_REQUEST'):authorize_one_shot(w.databases.migration_target,args)
    consent(w,first,enabled=False)
    with pytest.raises(JobDenied,match='SINGLE_REQUEST'):authorize_one_shot(w.databases.migration_target,replace(args,request_id=uuid4()))
