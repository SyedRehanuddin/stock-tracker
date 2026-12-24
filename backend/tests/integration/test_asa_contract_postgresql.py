"""Documented ASA fixtures through guarded quota/fencing SQL; no native wire."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json

import pytest
from sqlalchemy import event,func,select,text,update
from sqlalchemy.orm import Session

from backend.app.auth.service import AuthFailure
from backend.app.database import models as db
from backend.app.observations.price_history import EvidenceOrigin
from backend.app.providers.amazon.transport import HTTPResponse
from backend.app.quotas.models import ProviderQuotaReservation,ProviderQuotaWindow
from backend.app.real_checks.execution import OfflineCheckExecutor
from backend.app.real_checks.models import RealCheckJob
from backend.tests.integration.test_recurring_checks_postgresql import (
    recurring,work,quota,ready,response,attempts,local_database_only,
)
from backend.tests.integration.test_price_history_postgresql import saved

pytestmark=pytest.mark.db_integration


def raw(w,stream,state='AVAILABLE',*,cost='5',**changes):
    value=response(w,stream,state)
    payload=json.loads(value.body)
    payload.update(asin_in_url=payload['asin'],url='https://www.amazon.in/dp/'+payload['asin'])
    payload.update(changes)
    return replace(value,body=json.dumps(payload).encode(),headers=() if cost is None else (('Asa-Cost',cost),))


def replay(w,claim,value):
    with OfflineCheckExecutor.asa_documentation_fixtures(w.databases.app_target,[value]) as executor:
        return executor.run(claim)


@pytest.mark.parametrize('state',['AVAILABLE','UNAVAILABLE'])
def test_documented_asa_general_shape_is_fenced_and_stored_as_offline_only(recurring,quota,state):
    w=recurring
    stream,_,_,subscriptions,job=ready(w)
    claim=w.jobs.claim_execution(lease_seconds=90)
    outcome=replay(w,claim,raw(w,stream,state))
    assert outcome.status=='PERSISTED'
    row=attempts(w)[0]
    assert row.real_job_id==job and row.provider_id=='amazon-scraper-api'
    assert row.tracking_context=='GENERAL' and row.verified_pin is None and not row.simulated
    assert row.availability==state
    assert (row.price_amount is None)==(state=='UNAVAILABLE')
    assert quota.ledger.reserve('amazon-scraper-api',claim.request_id).state=='CHARGED'
    assert quota.ledger.balance('amazon-scraper-api').used==5
    with Session(w.databases.application) as s:
        assert s.get(RealCheckJob,job).source_origin=='OFFLINE_FIXTURE'
        assert s.scalar(select(func.count()).select_from(db.StockEvent))==0
        assert s.scalar(select(func.count()).select_from(db.NotificationOutbox))==0
        assert s.get(db.UserSubscription,subscriptions[0]).next_check_at>row.check_completed_at


@pytest.mark.parametrize('cost',[None,'0','15','5.0'])
def test_missing_or_conflicting_cost_persists_only_unknown_and_keeps_debit(recurring,quota,cost):
    w=recurring
    stream,_,_,_,job=ready(w)
    claim=w.jobs.claim_execution(lease_seconds=90)
    assert replay(w,claim,raw(w,stream,cost=cost)).status=='PERSISTED'
    row=attempts(w)[0]
    assert row.availability=='UNKNOWN' and row.price_amount is None and row.observed_at is None
    assert quota.ledger.reserve('amazon-scraper-api',claim.request_id).state=='UNCERTAIN'
    assert quota.ledger.balance('amazon-scraper-api').used==5
    assert replay(w,claim,raw(w,stream)).status=='NOT_DISPATCHED'
    assert len(attempts(w))==1


@pytest.mark.parametrize('status',[401,402,403,404,429,504])
def test_auth_exhaustion_rate_and_transport_errors_never_refund_or_make_stock(recurring,quota,status):
    w=recurring
    stream,_,_,_,_=ready(w)
    claim=w.jobs.claim_execution(lease_seconds=90)
    failure=HTTPResponse(b'{"error":"private provider text"}',status=status,headers=(('Asa-Cost','0'),))
    assert replay(w,claim,failure).status=='PERSISTED'
    row=attempts(w)[0]
    assert row.availability=='UNKNOWN' and row.price_amount is None
    assert 'private' not in row.error_details
    assert quota.ledger.reserve('amazon-scraper-api',claim.request_id).state=='UNCERTAIN'


def test_concurrent_same_claim_charges_and_persists_once(recurring,quota):
    w=recurring
    stream,_,_,_,job=ready(w,owners=2)
    claim=w.jobs.claim_execution(lease_seconds=90)
    value=raw(w,stream)
    with ThreadPoolExecutor(max_workers=3) as pool:
        outcomes=list(pool.map(lambda _:replay(w,claim,value),range(3)))
    assert sum(r.status=='PERSISTED' for r in outcomes)==1
    assert len(attempts(w))==1 and quota.ledger.balance('amazon-scraper-api').used==5


def test_expired_claim_cannot_consume_response_or_reserve_credits(recurring,quota):
    w=recurring
    stream,_,_,_,_=ready(w)
    claim=w.jobs.claim_execution(lease_seconds=90)
    w.expire(claim)
    with OfflineCheckExecutor.asa_documentation_fixtures(w.databases.app_target,[raw(w,stream)]) as executor:
        assert executor.run(claim).status=='NOT_DISPATCHED'
        assert executor._transport.exchange(None).status==200
    assert not attempts(w) and quota.ledger.balance('amazon-scraper-api').used==0


def test_clair_job_cannot_use_asa_response_mode_or_budget(recurring,quota):
    w=recurring
    stream,_,_,_,_=ready(w,provider='clair',pin='700001')
    claim=w.jobs.claim_execution(lease_seconds=90)
    assert replay(w,claim,response(w,stream)).status=='NOT_DISPATCHED'
    assert not attempts(w) and quota.ledger.balance('amazon-scraper-api').used==0
    with Session(w.databases.application) as s:
        assert s.scalar(select(func.count()).select_from(ProviderQuotaReservation))==0


def test_persistence_rollback_never_refunds_or_replays_known_charge(recurring,quota):
    w=recurring
    stream,_,_,_,_=ready(w)
    claim=w.jobs.claim_execution(lease_seconds=90)
    def fail(session,*args):
        if any(isinstance(row,db.StockCheckAttempt) for row in session.new):
            raise RuntimeError('SYNTHETIC_ASA_PERSISTENCE_ROLLBACK')
    event.listen(Session,'before_flush',fail)
    try:
        with pytest.raises(RuntimeError,match='SYNTHETIC_ASA'):
            replay(w,claim,raw(w,stream))
    finally:event.remove(Session,'before_flush',fail)
    assert not attempts(w)
    assert quota.ledger.reserve('amazon-scraper-api',claim.request_id).state=='CHARGED'
    assert replay(w,claim,raw(w,stream)).status=='NOT_DISPATCHED'


def test_exhausted_finite_cap_cannot_consume_another_fixture(recurring,quota):
    w=recurring
    with w.databases.migration.begin() as c:
        c.execute(update(ProviderQuotaWindow).where(ProviderQuotaWindow.id==quota.window).values(cap=5))
    stream,_,_,subscriptions,_=ready(w)
    first=w.jobs.claim_execution(lease_seconds=90)
    assert replay(w,first,raw(w,stream)).status=='PERSISTED'
    w.mutate(update(db.UserSubscription).where(db.UserSubscription.id==subscriptions[0]).values(next_check_at=func.now()-text("interval '1 second'")))
    assert w.jobs.admit(stream)!=first.job_id
    second=w.jobs.claim_execution(lease_seconds=90)
    with OfflineCheckExecutor.asa_documentation_fixtures(w.databases.app_target,[raw(w,stream)]) as executor:
        assert executor.run(second).status=='NOT_DISPATCHED'
        assert executor._transport.exchange(None).status==200
    assert len(attempts(w))==1 and quota.ledger.balance('amazon-scraper-api').used==5


def test_owner_history_and_clair_pin_contexts_cannot_mix(recurring,quota,saved):
    w=recurring
    target=saved.create()
    w.jobs.admit(target.stream)
    claim=w.jobs.claim_execution(lease_seconds=90)
    assert replay(w,claim,raw(w,target.stream)).status=='PERSISTED'
    history=saved.read(target,origin=EvidenceOrigin.OFFLINE_FIXTURE)
    assert len(history.points)==1 and history.extrema.lowest.amount==history.extrema.highest.amount==4013
    assert history.scope.provider_id=='amazon-scraper-api' and not history.scope.live_verified
    with Session(w.databases.application) as s:
        asin=s.get(db.ObservationStream,target.stream).external_id
    other=saved.create(provider='clair',pin='700001',asin=asin)
    assert saved.read(other,origin=EvidenceOrigin.OFFLINE_FIXTURE).points==()
    for token,subscription,stream in [(other.token,target.subscription,target.stream),
        (target.token,target.subscription,other.stream)]:
        with pytest.raises(AuthFailure) as caught:
            saved.reader.history(token,subscription,stream,origin=EvidenceOrigin.OFFLINE_FIXTURE,max_snapshot_rows=500)
        assert caught.value.status==404
