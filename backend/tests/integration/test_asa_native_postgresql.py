"""Guarded synthetic ASA native pipeline; no external sockets or real funding."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
import json
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, event, func, select, update, text
from sqlalchemy.orm import Session

from backend.app.database import models as db
from backend.app.auth.config import AuthSettings
from backend.app.auth.service import AuthService, AuthFailure
from backend.app.quotas.controls import ExecutionApproval, ProviderExecutionControl, approve_execution, stop_execution
from backend.app.quotas.models import ProviderQuotaWindow, ProviderQuotaReservation
from backend.app.real_checks.models import RealCheckJob, RealCheckBeneficiary
from backend.app.real_checks.one_shot import OneShotApproval
from backend.app.real_checks.one_shot_models import ClairOneShotAuthorization as Authorization
from backend.app.real_checks.service import JobDenied
from backend.app.providers.amazon.transport import HTTPResponse
from backend.tests.integration.test_amazon_onboarding_postgresql import amazon
from backend.tests.integration.test_watchlist_postgresql import watch
from backend.tests.integration.test_provider_quotas_postgresql import quota
from backend.tests.integration.test_recurring_checks_postgresql import response, attempts, local_database_only

pytestmark = pytest.mark.db_integration


@pytest.fixture
def asa(amazon, quota):
    from backend.app.real_checks.asa_execution import ASAChecks
    from backend.app.real_checks.asa_one_shot import authorize_asa, ASAConsent
    from backend.app.real_checks.asa_routes import ASAEntry
    from backend.app.watchlist.service import WatchlistService
    from backend.app.watchlist.config import WatchlistSettings
    w,q=amazon,quota
    auth=AuthService(lambda:w.databases.application,lambda:AuthSettings())
    service=WatchlistService(auth,lambda:WatchlistSettings())
    item=service.add_asa(w.tokens[0],ASAEntry(input='B0GQTSHLLR',country='in'))
    with Session(w.databases.application) as s:
        sub=s.get(db.UserSubscription,item.subscription_id)
        stream=s.scalar(select(db.ObservationStream.id).where(db.ObservationStream.product_id==sub.product_id))
        due=sub.next_check_at
    with w.databases.migration.begin() as c:
        c.execute(update(ProviderQuotaWindow).where(ProviderQuotaWindow.id==q.window).values(cap=5))
    revision=approve_execution(w.databases.migration_target,'amazon-scraper-api',
        ExecutionApproval(q.window,uuid4(),q.policy.verified_until,True,True))
    with ASAChecks(w.databases.app_target) as jobs:
        value=SimpleNamespace(databases=w.databases,watch=w,auth=auth,jobs=jobs,quota=q,
            sub=item.subscription_id,stream=stream,due=due,service=service,revision=revision)
        def approve(**changes):
            with w.databases.application.connect() as c:now=c.scalar(select(func.clock_timestamp()))
            a=OneShotApproval(w.users[0],value.sub,stream,uuid4(),q.window,revision,uuid4(),now+timedelta(minutes=5))
            return authorize_asa(w.databases.migration_target,replace(a,**changes))
        value.approve=approve
        value.consent=lambda job,who=0,enabled=True:ASAConsent(auth).set(w.tokens[who],value.sub,job,enabled=enabled)
        try:yield value
        finally:
            with w.databases.migration.begin() as c:
                ids=select(RealCheckJob.id).where(RealCheckJob.stream_id==stream)
                c.execute(delete(db.StockCheckAttempt).where(db.StockCheckAttempt.stream_id==stream))
                c.execute(delete(RealCheckBeneficiary).where(RealCheckBeneficiary.job_id.in_(ids)))
                c.execute(delete(Authorization).where(Authorization.job_id.in_(ids)))
                c.execute(delete(RealCheckJob).where(RealCheckJob.id.in_(ids)))
                c.execute(delete(ProviderExecutionControl).where(ProviderExecutionControl.provider_id=='amazon-scraper-api'))


def run(w,claim,raw):
    from backend.app.real_checks.asa_execution import ASAExecutor
    with ASAExecutor.offline_fixture(w.databases.app_target,[raw]) as executor:
        return asyncio.run(executor.run(claim))


def raw(w,state='AVAILABLE',cost='5',**changes):
    result=response(w,w.stream,state)
    payload=json.loads(result.body);payload.update(changes)
    return replace(result,body=json.dumps(payload).encode(),headers=() if cost is None else (('Asa-Cost',cost),))


@pytest.mark.parametrize('state',['AVAILABLE','UNAVAILABLE'])
def test_owned_general_one_shot_uses_five_credits_and_preserves_pause(asa,state):
    w=asa;job=w.approve()
    assert w.jobs.claim_execution(lease_seconds=90) is None
    assert w.jobs.claim_one_shot(job) is None
    assert w.consent(job)['state']=='CONSENTED'
    claim=w.jobs.claim_one_shot(job)
    assert claim and w.jobs.claim_one_shot(job) is None
    assert run(w,claim,raw(w,state)).status=='PERSISTED'
    assert run(w,claim,raw(w,state)).status=='NOT_DISPATCHED'
    row=attempts(w)[0]
    assert row.provider_id=='amazon-scraper-api' and row.tracking_context=='GENERAL' and row.verified_pin is None
    assert row.availability==state and (row.price_amount is None)==(state=='UNAVAILABLE')
    debit=w.quota.ledger.reserve('amazon-scraper-api',claim.request_id)
    assert debit.state=='CHARGED' and debit.units==5 and debit.billing_unit=='LEGACY_UNITS'
    with Session(w.databases.application) as s:
        assert s.get(db.UserSubscription,w.sub).status=='PAUSED'
        assert s.get(db.UserSubscription,w.sub).next_check_at==w.due
        assert s.get(RealCheckJob,job).source_origin=='OFFLINE_FIXTURE'
        assert s.scalar(select(func.count()).select_from(db.NotificationOutbox))==0
        assert s.scalar(select(func.count()).select_from(db.StockEvent))==0


@pytest.mark.parametrize('cost',[None,'0','15','5.0'])
def test_uncertain_cost_is_unknown_and_never_reusable(asa,cost):
    w=asa;job=w.approve();w.consent(job);claim=w.jobs.claim_one_shot(job)
    assert run(w,claim,raw(w,cost=cost)).status=='PERSISTED'
    assert attempts(w)[0].availability=='UNKNOWN'
    assert w.quota.ledger.reserve('amazon-scraper-api',claim.request_id).state=='UNCERTAIN'
    with pytest.raises(JobDenied):w.approve()


def test_owner_and_pin_isolation_and_duplicate_admission(asa):
    w=asa;job=w.approve()
    with pytest.raises(AuthFailure) as error:w.consent(job,who=1)
    assert error.value.status==404
    with pytest.raises(JobDenied):w.approve(owner_id=w.watch.users[1])
    with pytest.raises(JobDenied):w.approve()
    w.consent(job)
    with ThreadPoolExecutor(max_workers=3) as pool:claims=list(pool.map(lambda _:w.jobs.claim_one_shot(job),range(3)))
    assert sum(c is not None for c in claims)==1


def test_wrong_evidence_origin_is_rejected_before_claim_or_reservation(asa):
    w=asa;job=w.approve();w.consent(job)
    with w.databases.migration.begin() as c:
        c.execute(update(RealCheckJob).where(RealCheckJob.id==job).values(source_origin='NATIVE_HTTPS'))
    assert w.jobs.claim_one_shot(job) is None
    assert not attempts(w) and w.quota.ledger.balance('amazon-scraper-api').used==0


def test_expired_lease_is_never_replayed_or_automatically_readmitted(asa):
    w=asa;job=w.approve();w.consent(job);claim=w.jobs.claim_one_shot(job)
    with w.databases.migration.begin() as c:
        c.execute(text("UPDATE stocktracker.real_check_jobs SET claimed_at=clock_timestamp()-interval '10 seconds',lease_expires_at=clock_timestamp()-interval '1 second' WHERE id=:id"),{'id':job})
    assert run(w,claim,raw(w)).status=='NOT_DISPATCHED'
    w.jobs.recover()
    with Session(w.databases.application) as s:
        assert s.get(RealCheckJob,job).state=='CANCELED' and s.get(Authorization,job).consented_at is not None
    assert w.jobs.claim_one_shot(job) is None and not attempts(w)
    assert w.quota.ledger.balance('amazon-scraper-api').used==0


@pytest.mark.parametrize('change',['cancel','stop','label','disable','expired'])
def test_revocation_prevents_claim_without_quota_or_observation(asa,change):
    w=asa;job=w.approve();w.consent(job)
    if change=='cancel':w.consent(job,enabled=False)
    elif change=='stop':stop_execution(w.databases.migration_target,'amazon-scraper-api')
    else:
        with w.databases.migration.begin() as c:
            if change=='label':c.execute(update(db.UserSubscription).where(db.UserSubscription.id==w.sub).values(label='Changed'))
            elif change=='disable':c.execute(update(db.User).where(db.User.id==w.watch.users[0]).values(status='DISABLED'))
            else:c.execute(text("UPDATE stocktracker.clair_one_shot_authorizations SET approved_at=approved_at-interval '1 hour',expires_at=expires_at-interval '1 hour',consented_at=consented_at-interval '1 hour' WHERE job_id=:id"),{'id':job})
    assert w.jobs.claim_one_shot(job) is None and not attempts(w)
    assert w.quota.ledger.balance('amazon-scraper-api').used==0


def test_observation_rollback_preserves_prepaid_charge_and_fences_replay(asa):
    w=asa;job=w.approve();w.consent(job);claim=w.jobs.claim_one_shot(job)
    def fail(session,*args):
        if any(isinstance(r,db.StockCheckAttempt) for r in session.new):raise RuntimeError('SYNTHETIC_ASA_ROLLBACK')
    event.listen(Session,'before_flush',fail)
    try:
        with pytest.raises(RuntimeError,match='SYNTHETIC_ASA'):run(w,claim,raw(w))
    finally:event.remove(Session,'before_flush',fail)
    assert not attempts(w) and w.quota.ledger.reserve('amazon-scraper-api',claim.request_id).state=='CHARGED'
    assert run(w,claim,raw(w)).status=='NOT_DISPATCHED'


@pytest.mark.parametrize('offset,allowed',[(-1,True),(0,True),(1,False)])
def test_exact_latest_claim_cutoff_uses_database_clock(asa,monkeypatch,offset,allowed):
    from backend.app.real_checks.asa_execution import ASAChecks
    w=asa;job=w.approve();w.consent(job)
    with Session(w.databases.application) as s:expiry=s.get(Authorization,job).expires_at
    monkeypatch.setattr(ASAChecks,'_now',staticmethod(lambda s:expiry-timedelta(seconds=90)+timedelta(microseconds=offset)))
    claim=w.jobs.claim_one_shot(job)
    assert (claim is not None)==allowed
    if claim:assert claim.expires_at<=expiry


@pytest.mark.parametrize('change',['cancel','stop','disable','label'])
def test_revalidation_after_synthetic_wire_retains_debit_but_rejects_observation(asa,monkeypatch,change):
    from backend.app.providers.amazon.asa_native import OfflineASAHTTP
    w=asa;job=w.approve();w.consent(job);claim=w.jobs.claim_one_shot(job)
    original=OfflineASAHTTP._send_once
    async def changed(*args):
        result=await original(*args)
        if change=='cancel':w.consent(job,enabled=False)
        elif change=='stop':stop_execution(w.databases.migration_target,'amazon-scraper-api')
        else:
            with w.databases.migration.begin() as c:
                if change=='disable':c.execute(update(db.User).where(db.User.id==w.watch.users[0]).values(status='DISABLED'))
                else:c.execute(update(db.UserSubscription).where(db.UserSubscription.id==w.sub).values(label='Changed'))
        return result
    monkeypatch.setattr(OfflineASAHTTP,'_send_once',changed)
    assert run(w,claim,raw(w)).status=='REJECTED' and not attempts(w)
    assert w.quota.ledger.reserve('amazon-scraper-api',claim.request_id).state=='CHARGED'


@pytest.mark.parametrize('mode',['cancel','decode_deadline','mapping_deadline'])
def test_cancellation_and_end_to_end_processing_deadline(asa,monkeypatch,mode):
    from backend.app.real_checks import asa_execution as execution
    from backend.app.providers.amazon.asa_native import OfflineASAHTTP
    from backend.app.providers.amazon.transport import TransportFailure
    from backend.app.providers import ErrorCode
    w=asa;job=w.approve();w.consent(job);claim=w.jobs.claim_one_shot(job)
    if mode=='cancel':
        async def cancel(*args):raise asyncio.CancelledError()
        monkeypatch.setattr(OfflineASAHTTP,'_send_once',cancel)
        with pytest.raises(asyncio.CancelledError):run(w,claim,raw(w))
        assert not attempts(w) and w.quota.ledger.reserve('amazon-scraper-api',claim.request_id).state=='UNCERTAIN'
    else:
        clock=[0.0];monkeypatch.setattr(execution,'monotonic',lambda:clock[0])
        from backend.app.providers.amazon import secure_http
        monkeypatch.setattr(secure_http,'monotonic',lambda:clock[0])
        if mode=='decode_deadline':
            def decode(*args,**kwargs):clock[0]=61;raise TransportFailure(ErrorCode.INVALID_DATA)
            monkeypatch.setattr(execution,'decode_response',decode)
        else:
            original=execution.amazon_scraper_result
            def mapping(*args,**kwargs):result=original(*args,**kwargs);clock[0]=61;return result
            monkeypatch.setattr(execution,'amazon_scraper_result',mapping)
        assert run(w,claim,raw(w)).status=='PERSISTED'
        row=attempts(w)[0]
        assert row.availability=='UNKNOWN' and row.price_amount is None and row.error_code=='TIMEOUT'
        assert w.quota.ledger.reserve('amazon-scraper-api',claim.request_id).state=='CHARGED'


def test_https_owner_api_security_and_native_provenance_isolation(asa):
    import secrets
    from fastapi.testclient import TestClient
    from backend.app.main import create_app
    from backend.app.browser.config import BrowserSettings
    from backend.app.browser.security import SESSION_COOKIE
    w=asa;job=w.approve();origin='https://localhost:8444'
    app=create_app(database_settings=w.databases.app_target.settings,auth_settings=AuthSettings(),
        browser_settings=BrowserSettings(origin,secrets.token_bytes(64)),tracking_preview=True,asa_private=True)
    path=f'/api/watchlist/{w.sub}/asa-private/consent'
    with TestClient(app,base_url=origin,client=('127.0.0.1',50000)) as client:
        client.cookies.set(SESSION_COOKIE,w.watch.tokens[0])
        assert client.post(path,json={'job_id':str(job)},headers={'Origin':origin}).status_code==403
        csrf=client.get('/api/browser/auth/csrf',headers={'Origin':origin,'X-StockTracker-CSRF':'bootstrap'}).json()['csrf_token']
        headers={'Origin':origin,'X-CSRF-Token':csrf}
        assert client.post(path,headers=headers,json={'job_id':str(job),'owner':'forged'}).status_code==422
        assert client.post(path,headers=headers,json={'job_id':str(job)}).json()['state']=='CONSENTED'
        assert client.post(path+'?enable=1',headers=headers,json={'job_id':str(job)}).status_code==422
        assert client.post('/api/watchlist/asa-private/products',headers=headers,
            json={'input':'B0DRD8D59Z','country':'in','pin':'700001'}).status_code==422
        stream_path=f'/api/watchlist/{w.sub}/asa-private/streams'
        assert client.get(stream_path).json()['items'][0]['context']=='GENERAL'
        claim=w.jobs.claim_one_shot(job);assert run(w,claim,raw(w)).status=='PERSISTED'
        hp=f'/api/watchlist/{w.sub}/asa-private/history?stream_id={w.stream}'
        assert client.get(hp).json()['items']==[]
        # Only guarded test-role synthetic provenance for reader coverage, not a
        # genuine ASA receipt or a modification to any development evidence.
        with w.databases.migration.begin() as c:c.execute(update(RealCheckJob).where(RealCheckJob.id==job).values(source_origin='NATIVE_HTTPS'))
        result=client.get(hp);assert result.status_code==200
        data=result.json();assert data['automatic_monitoring'] is False and data['delivery_location']=='UNVERIFIED'
        assert data['items'][0]['price']['amount']=='4013' and data['extrema']['lowest']['amount']=='4013'
        assert client.get(hp+'&limit=101').status_code==422
        assert client.get(hp+'&limit=1&limit=2').status_code==422
        assert client.get(hp,headers={'Origin':'https://evil.invalid'}).status_code==403
        assert client.get(hp,headers={'Host':'evil.invalid'}).status_code==403
        client.cookies.set(SESSION_COOKIE,w.watch.tokens[1])
        assert client.get(hp).status_code==404
        from backend.app.real_checks.asa_routes import ASAEntry
        second=w.service.add_asa(w.watch.tokens[1],ASAEntry(input='B0GQTSHLLR',country='in'))
        other=client.get(f'/api/watchlist/{second.subscription_id}/asa-private/history?stream_id={w.stream}')
        assert other.status_code==200 and other.json()['items']==[]


def test_operator_inspection_and_preflight_never_mutate_or_dispatch(asa,monkeypatch,capsys):
    from tools import asa_first_request as helper
    w=asa;job=w.approve()
    def denied(*args,**kwargs):pytest.fail('Read-only operation tried provisioning')
    monkeypatch.setattr(helper,'provision_window',denied)
    args=SimpleNamespace(owner=w.watch.users[0],subscription=w.sub,stream=w.stream,asin='B0GQTSHLLR',job=job)
    with pytest.raises(helper.Stop):helper.preflight(w.databases.app_target,args)
    helper.inspect(w.databases.app_target,args)
    assert 'debit: NONE' in capsys.readouterr().out
    with Session(w.databases.application) as s:
        assert s.get(RealCheckJob,job).state=='READY' and s.get(RealCheckJob,job).generation==0
        assert s.get(Authorization,job).consented_at is None
    assert not attempts(w) and w.quota.ledger.balance('amazon-scraper-api').used==0
