"""Guarded synthetic two-predecessor recovery; never use development evidence."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from uuid import uuid4

import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.database import models as db
from backend.app.quotas.controls import ProviderExecutionControl, stop_execution
from backend.app.quotas.models import ProviderQuotaReservation
from backend.app.quotas.service import QuotaDenied
from backend.app.real_checks.models import RealCheckJob, RealCheckBeneficiary
from backend.app.real_checks.one_shot import (
    ConsentedAbandonmentReview, authorize_one_shot, consented_abandonment_chain,
    expired_unsent_authorization,
)
from backend.app.real_checks.one_shot_models import ClairOneShotAuthorization as Authorization
from backend.app.real_checks.service import JobDenied
from backend.tests.integration.test_clair_one_shot_recovery_postgresql import (
    free_shot, shot, amazon, watch, quota, consent, age_and_stop, fresh, snapshot,
)
from backend.tests.integration.test_clair_one_shot_postgresql import local_database_only

pytestmark = pytest.mark.db_integration


@pytest.fixture
def chain(free_shot, request):
    w = free_shot
    first = w.approve()
    age_and_stop(w, first)
    consent(w, first, enabled=False)
    second = authorize_one_shot(w.databases.migration_target,
        fresh(w, first, expected_revision=snapshot(w, first)[2]['revision']))
    consent(w, second)
    activity = getattr(request, 'param', None)
    if activity in {'claim', 'intent'}:
        claim = w.jobs.claim_one_shot(second)
        assert claim is not None
        if activity == 'intent':
            w.quota.ledger.reserve('clair',claim.request_id)
            assert w.jobs.record_execution_intent(claim)
    if activity in {'reserved', 'released', 'uncertain'}:
        with Session(w.databases.application) as s:
            key = s.get(RealCheckJob, second).request_id
        w.quota.ledger.reserve('clair', key)
        if activity == 'released': w.quota.ledger.settle('clair', key, 'RELEASED', not_sent=True)
        if activity == 'uncertain': assert w.quota.ledger.begin_dispatch('clair', key)
    # Age the entire synthetic chain together; preserve approval/cancel ordering.
    with w.databases.migration.begin() as c:
        c.execute(text("UPDATE stocktracker.clair_one_shot_authorizations SET approved_at=approved_at-interval '1 hour',expires_at=expires_at-interval '1 hour',consented_at=consented_at-interval '1 hour' WHERE job_id IN (:a,:b)"), {'a':first,'b':second})
        c.execute(text("UPDATE stocktracker.provider_quota_windows SET starts_at=starts_at-interval '1 hour',ends_at=ends_at-interval '1 hour',verified_at=verified_at-interval '1 hour',verified_until=verified_until-interval '1 hour' WHERE id IN (SELECT window_id FROM stocktracker.clair_one_shot_authorizations WHERE job_id IN (:a,:b))"), {'a':first,'b':second})
        c.execute(text("UPDATE stocktracker.real_check_jobs SET created_at=created_at-interval '1 hour',finished_at=finished_at-interval '1 hour' WHERE id IN (:a,:b)"), {'a':first,'b':second})
        c.execute(text("UPDATE stocktracker.provider_execution_controls SET approved_at=approved_at-interval '1 hour',expires_at=expires_at-interval '1 hour' WHERE provider_id='clair'"))
    stop_execution(w.databases.migration_target, 'clair')
    w.first, w.second = first, second
    w.review = ConsentedAbandonmentReview(first, second)
    return w


def proof(w, *, pending=False, review=None, new_window_id=None):
    with Session(w.databases.application) as s:
        return consented_abandonment_chain(s, review or w.review,
            s.scalar(select(func.clock_timestamp())), pending=pending, new_window_id=new_window_id)


def successor(w):
    args = fresh(w, w.second, expected_revision=snapshot(w, w.second)[2]['revision'])
    return replace(args, canceled_predecessor_id=None, consented_abandonment=w.review)


def test_authenticated_withdrawal_retains_consent_then_new_job_requires_fresh_consent(chain):
    w = chain
    assert proof(w, pending=True) and not proof(w)
    before = snapshot(w, w.second)
    assert consent(w, w.second, enabled=False)['state'] == 'CANCELED'
    assert snapshot(w, w.second) == before and before[0]['consented_at'] is not None
    assert proof(w)
    new = successor(w)
    with pytest.raises(JobDenied):
        authorize_one_shot(w.databases.migration_target, replace(new, consented_abandonment=None))
    third = authorize_one_shot(w.databases.migration_target, new)
    assert w.jobs.claim_one_shot(third) is None
    assert consent(w, third)['state'] == 'CONSENTED'
    assert w.jobs.claim_one_shot(third) is not None
    with Session(w.databases.application) as s:
        assert s.get(RealCheckJob, third).cycle_number == 3
        assert s.get(Authorization, w.second).consented_at == before[0]['consented_at']
        assert s.get(db.UserSubscription, w.sub).status == 'PAUSED'
        assert s.scalar(select(func.count()).select_from(ProviderQuotaReservation)) == 0
        assert s.scalar(select(func.count()).select_from(db.StockCheckAttempt)) == 0


@pytest.mark.parametrize('chain', ['claim','intent','reserved','released','uncertain'], indirect=True)
def test_any_execution_or_billing_evidence_blocks_abandonment(chain):
    w = chain
    consent(w, w.second, enabled=False)
    assert proof(w) is None


@pytest.mark.parametrize('fault', ['wrong_first','reversed','foreign_owner','no_consent',
    'generation','beneficiary','extra_job'])
def test_closed_chain_proof_rejects_unsafe_or_ambiguous_history(chain, fault):
    w = chain
    consent(w, w.second, enabled=False)
    review = w.review
    if fault == 'wrong_first': review = ConsentedAbandonmentReview(uuid4(), w.second)
    elif fault == 'reversed': review = ConsentedAbandonmentReview(w.second, w.first)
    else:
        with w.databases.migration.begin() as c:
            if fault == 'foreign_owner':
                c.execute(update(Authorization).where(Authorization.job_id==w.second).values(owner_id=uuid4()))
            elif fault == 'no_consent':
                c.execute(update(Authorization).where(Authorization.job_id==w.second).values(consented_at=None))
            elif fault == 'generation':
                c.execute(update(RealCheckJob).where(RealCheckJob.id==w.second).values(generation=1))
            elif fault == 'beneficiary':
                a=c.execute(select(Authorization).where(Authorization.job_id==w.second)).mappings().one()
                c.execute(RealCheckBeneficiary.__table__.insert().values(job_id=w.second,generation=1,
                    subscription_id=w.sub,user_id=a['owner_id'],subscription_updated_at=a['subscription_updated_at']))
            elif fault == 'extra_job':
                c.execute(RealCheckJob.__table__.insert().values(stream_id=w.stream,request_id=uuid4(),
                    cycle_number=3,kind='PROVIDER_EXECUTION',source_origin='OFFLINE_FIXTURE',state='READY'))
    assert proof(w, review=review) is None


def test_database_prevents_unverified_window_evidence_before_recovery(chain):
    w=chain
    consent(w,w.second,enabled=False)
    with pytest.raises(IntegrityError):
        with w.databases.migration.begin() as c:
            c.execute(text("UPDATE stocktracker.provider_quota_windows SET entitlement_verified=false WHERE id=(SELECT window_id FROM stocktracker.clair_one_shot_authorizations WHERE job_id=:j)"),{'j':w.second})
    assert proof(w) is not None  # Rejected write rolled back; genuine proof remains.


@pytest.mark.parametrize('fault', ['owner','request','window','evidence','review'])
def test_successor_cannot_reuse_or_change_reviewed_bindings(chain, fault):
    w = chain
    consent(w, w.second, enabled=False)
    with Session(w.databases.application) as s:
        request=s.get(RealCheckJob,w.second).request_id
    old=snapshot(w,w.second)[0]
    args=successor(w)
    changes={'owner':{'owner_id':w.watch.users[1]},'request':{'request_id':request},
        'window':{'window_id':old['window_id']},'evidence':{'evidence_id':old['evidence_id']},
        'review':{'consented_abandonment':ConsentedAbandonmentReview(uuid4(),w.second)}}
    with pytest.raises((JobDenied,QuotaDenied)):
        authorize_one_shot(w.databases.migration_target,replace(args,**changes[fault]))


def test_new_stop_after_review_cannot_be_overwritten(chain):
    w=chain
    consent(w,w.second,enabled=False)
    reviewed=snapshot(w,w.second)[2]['revision']
    stop_execution(w.databases.migration_target,'clair')
    with pytest.raises(QuotaDenied,match='STOP_REVISION'):
        fresh(w,w.second,expected_revision=reviewed)
    assert snapshot(w,w.second)[2]['enabled'] is False


def test_concurrent_successor_admission_creates_only_one_cycle(chain):
    w=chain
    consent(w,w.second,enabled=False)
    args=successor(w)
    def admit(_):
        try:return authorize_one_shot(w.databases.migration_target,replace(args,request_id=uuid4()))
        except JobDenied:return None
    with ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(admit,range(2)))
    assert sum(row is not None for row in rows)==1
    assert proof(w) is None  # A third job closes this one-use recovery policy.


def test_third_unused_attempt_cannot_recover_through_the_old_policy(chain):
    w=chain
    consent(w,w.second,enabled=False)
    third=authorize_one_shot(w.databases.migration_target,successor(w))
    age_and_stop(w,third)
    consent(w,third,enabled=False)
    with Session(w.databases.application) as s:
        assert expired_unsent_authorization(s,s.get(RealCheckJob,third),s.scalar(select(func.clock_timestamp())))
    args=fresh(w,third,expected_revision=snapshot(w,third)[2]['revision'])
    with pytest.raises(JobDenied,match='UNRESOLVED'):
        authorize_one_shot(w.databases.migration_target,args)


def test_helper_accepts_only_the_explicit_reviewed_pair_after_owner_cancellation(chain, monkeypatch):
    from types import SimpleNamespace
    from tools import clair_first_request as helper
    w=chain
    args=SimpleNamespace(owner=w.watch.users[0],subscription=w.sub,stream=w.stream)
    consent(w,w.second,enabled=False)
    before=snapshot(w,w.second)
    # The helper's native IDs do not silently authorize a different fixture pair.
    with pytest.raises(helper.Stop):helper.preflight(w.databases.app_target,args)
    monkeypatch.setattr(helper,'REVIEWED_CONSENTED_CHAIN',w.review)
    due,review,revision=helper.preflight(w.databases.app_target,args)
    assert due==w.due and review==w.review and revision==before[2]['revision']
    assert snapshot(w,w.second)==before


def test_pending_owner_withdrawal_cannot_admit_successor(chain):
    w=chain
    assert proof(w,pending=True)
    args=successor(w)
    with pytest.raises(JobDenied,match='NOT_PROVEN'):
        authorize_one_shot(w.databases.migration_target,args)


def test_consented_withdrawal_uses_owner_cookie_csrf_and_trusted_origin(chain):
    import secrets
    from fastapi.testclient import TestClient
    from backend.app.main import create_app
    from backend.app.auth.config import AuthSettings
    from backend.app.browser.config import BrowserSettings
    from backend.app.browser.security import SESSION_COOKIE
    w=chain
    origin='https://localhost:5173'
    app=create_app(database_settings=w.databases.app_target.settings,auth_settings=AuthSettings(),
        browser_settings=BrowserSettings(origin,secrets.token_bytes(64)),tracking_preview=True,clair_private=True)
    path=f'/api/watchlist/{w.sub}/clair-private/consent'
    body={'job_id':str(w.second)}
    before=snapshot(w,w.second)
    with TestClient(app,base_url=origin,client=('127.0.0.1',50000)) as client:
        client.cookies.set(SESSION_COOKIE,w.watch.tokens[1])
        csrf=client.get('/api/browser/auth/csrf',headers={'Origin':origin,'X-StockTracker-CSRF':'bootstrap'}).json()['csrf_token']
        assert client.request('DELETE',path,headers={'Origin':origin,'X-CSRF-Token':csrf},json=body).status_code==404
        client.cookies.set(SESSION_COOKIE,w.watch.tokens[0])
        assert client.request('DELETE',path,headers={'Origin':origin},json=body).status_code==403
        csrf=client.get('/api/browser/auth/csrf',headers={'Origin':origin,'X-StockTracker-CSRF':'bootstrap'}).json()['csrf_token']
        assert client.request('DELETE',path,headers={'Origin':'https://evil.invalid','X-CSRF-Token':csrf},json=body).status_code==403
        assert proof(w) is None and snapshot(w,w.second)==before
        response=client.request('DELETE',path,headers={'Origin':origin,'X-CSRF-Token':csrf},json=body)
        assert response.status_code==200 and response.json()['state']=='CANCELED'
        assert response.json()['monitoring']=='PAUSED'
        assert response.json()['dispatch_performed_by_this_operation'] is False
    assert snapshot(w,w.second)==before and proof(w)


def test_consented_cancellation_rollback_retains_pending_chain(chain,monkeypatch):
    from backend.app.real_checks.provider_execution import ProviderChecks
    w=chain
    before=snapshot(w,w.second)
    original=ProviderChecks._terminal
    def fail(job,state,now):
        original(job,state,now)
        raise RuntimeError('SYNTHETIC_CONSENTED_CANCEL_ROLLBACK')
    monkeypatch.setattr(ProviderChecks,'_terminal',staticmethod(fail))
    with pytest.raises(RuntimeError,match='SYNTHETIC_CONSENTED_CANCEL_ROLLBACK'):
        consent(w,w.second,enabled=False)
    assert snapshot(w,w.second)==before
    assert proof(w,pending=True) and proof(w) is None


def test_unlinked_clair_observation_prevents_first_request_recovery(chain):
    from backend.app.observations.tracking import save_observation, _context
    from backend.app.providers import ComparisonContext, ProductIdentity
    from backend.tests.integration.test_tracking_postgresql import evidence
    w=chain
    consent(w,w.second,enabled=False)
    with Session(w.databases.application) as s, s.begin():
        stream=s.get(db.ObservationStream,w.stream)
        product=s.get(db.Product,stream.product_id)
        context=_context(product)
        row=save_observation(s,product.id,evidence(provider='clair',baseline=stream.baseline_version,
            identity=ProductIdentity('amazon-in','B0GQTSHLLR'),context=context,
            comparison=ComparisonContext('clair',context.tracking,'700001',stream.baseline_version)))
        assert row.real_job_id is None
    assert proof(w) is None


def test_unexpired_consented_authorization_cannot_be_abandoned(chain):
    w=chain
    consent(w,w.second,enabled=False)
    with w.databases.migration.begin() as c:
        c.execute(text("UPDATE stocktracker.clair_one_shot_authorizations SET approved_at=approved_at+interval '1 hour',expires_at=expires_at+interval '1 hour',consented_at=consented_at+interval '1 hour' WHERE job_id=:j"),{'j':w.second})
        c.execute(text("UPDATE stocktracker.provider_quota_windows SET starts_at=starts_at+interval '1 hour',ends_at=ends_at+interval '1 hour',verified_at=verified_at+interval '1 hour',verified_until=verified_until+interval '1 hour' WHERE id=(SELECT window_id FROM stocktracker.clair_one_shot_authorizations WHERE job_id=:j)"),{'j':w.second})
    assert proof(w) is None
