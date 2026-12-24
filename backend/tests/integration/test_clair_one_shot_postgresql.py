"""Legitimate onboarding to synthetic one-shot execution; external sockets denied."""
import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, event, func, select, update, text
from sqlalchemy.orm import Session
from sqlalchemy.exc import ProgrammingError
from backend.app.database import models as db
from backend.app.auth.config import AuthSettings
from backend.app.auth.service import AuthService, AuthFailure
from backend.app.quotas.controls import ExecutionApproval, ProviderExecutionControl, approve_execution, stop_execution
from backend.app.quotas.service import QuotaDenied
from backend.app.real_checks.models import RealCheckJob, RealCheckBeneficiary
from backend.app.real_checks.one_shot import OneShotApproval, OneShotConsent, authorize_one_shot
from backend.app.real_checks.one_shot_models import ClairOneShotAuthorization as Authorization
from backend.app.real_checks.provider_execution import ProviderChecks, ClairProviderExecutor
from backend.app.real_checks.service import JobDenied
from backend.tests.integration.test_amazon_onboarding_postgresql import amazon
from backend.tests.integration.test_watchlist_postgresql import watch
from backend.tests.integration.test_provider_quotas_postgresql import quota
from backend.tests.integration.test_clair_usd_postgresql import usd_policy, usd_wire
from backend.tests.integration.test_recurring_checks_postgresql import response, attempts, local_database_only

pytestmark=pytest.mark.db_integration


@pytest.fixture
def shot(amazon,quota):
    w,q=amazon,quota
    r=w.call('post','/api/watchlist/amazon',json={'input':'B0GQTSHLLR','country':'in','pin':'700001'})
    assert r.status_code==201
    sid=UUID(r.json()['subscription_id'])
    with Session(w.databases.application) as s:
        sub=s.get(db.UserSubscription,sid)
        stream=s.scalar(select(db.ObservationStream.id).where(db.ObservationStream.product_id==sub.product_id))
        due=sub.next_check_at
    policy=usd_policy(q)
    window=q.provision(policy)
    revision=approve_execution(w.databases.migration_target,'clair',ExecutionApproval(window,uuid4(),policy.verified_until,True,True))
    auth=AuthService(lambda:w.databases.application,lambda:AuthSettings())
    with ProviderChecks(w.databases.app_target) as jobs:
        value=SimpleNamespace(databases=w.databases,watch=w,jobs=jobs,quota=q,auth=auth,sub=sid,stream=stream,due=due)
        def approve(**changes):
            with w.databases.application.connect() as c:now=c.scalar(select(func.clock_timestamp()))
            a=OneShotApproval(w.users[0],sid,stream,uuid4(),window,revision,uuid4(),now+timedelta(minutes=5))
            return authorize_one_shot(w.databases.migration_target,replace(a,**changes))
        value.approve=approve
        try: yield value
        finally:
            with w.databases.migration.begin() as c:
                ids=select(RealCheckJob.id).where(RealCheckJob.stream_id==stream)
                c.execute(delete(db.StockCheckAttempt).where(db.StockCheckAttempt.stream_id==stream))
                c.execute(delete(RealCheckBeneficiary).where(RealCheckBeneficiary.job_id.in_(ids)))
                c.execute(delete(Authorization).where(Authorization.job_id.in_(ids)))
                c.execute(delete(RealCheckJob).where(RealCheckJob.id.in_(ids)))
                c.execute(delete(ProviderExecutionControl).where(ProviderExecutionControl.provider_id=='clair'))


def consent(w,job,who=0,enabled=True):
    return OneShotConsent(w.auth).set(w.watch.tokens[who],w.sub,job,enabled=enabled)


def execute(w,claim,raw):
    with ClairProviderExecutor.offline_fixture(w.databases.app_target,[raw]) as executor:
        return asyncio.run(executor.run(claim))


@pytest.mark.parametrize('state',['AVAILABLE','UNAVAILABLE'])
def test_paused_owned_one_shot_settles_exact_usd_without_resuming_or_scheduling(shot,usd_wire,state):
    w=shot; job=w.approve()
    assert w.jobs.claim_execution(lease_seconds=90) is None
    assert w.jobs.claim_one_shot(job) is None
    assert consent(w,job)['state']=='CONSENTED'
    assert consent(w,job)['state']=='CONSENTED'
    claim=w.jobs.claim_one_shot(job)
    assert claim and w.jobs.claim_one_shot(job) is None
    raw=response(w,w.stream,state)
    if state=='AVAILABLE':
        from backend.app.providers.amazon.transport import HTTPResponse
        payload=json.loads(raw.body)
        payload['product']['price']=4299;payload['product']['price_text']='₹4,299.00'
        raw=HTTPResponse(json.dumps(payload).encode())
    assert execute(w,claim,raw).status=='PERSISTED'
    assert execute(w,claim,raw).status=='NOT_DISPATCHED'
    rows=attempts(w)
    assert len(rows)==1 and rows[0].availability==state and rows[0].verified_pin=='700001'
    if state=='AVAILABLE':assert rows[0].price_amount==4299
    debit=w.quota.ledger.reserve('clair',claim.request_id)
    assert debit.state=='CHARGED' and debit.units==11500 and debit.billing_unit=='USD_MICROS'
    with Session(w.databases.application) as s:
        sub=s.get(db.UserSubscription,w.sub)
        assert sub.status=='PAUSED' and sub.next_check_at==w.due
        assert s.get(RealCheckJob,job).source_origin=='OFFLINE_FIXTURE'
        assert s.scalar(select(func.count()).select_from(db.NotificationOutbox))==0
        assert s.scalar(select(func.count()).select_from(db.StockEvent))==0


def test_foreign_owner_and_context_cannot_consume_authorization(shot):
    w=shot; job=w.approve()
    with pytest.raises(AuthFailure) as err:consent(w,job,who=1)
    assert err.value.status==404
    with pytest.raises(JobDenied):w.approve(owner_id=w.watch.users[1])
    assert w.jobs.claim_one_shot(job) is None


@pytest.mark.parametrize('stage',['before_claim','during_http'])
@pytest.mark.parametrize('mutation',['cancel','disable','label','global_pause','expiry'])
def test_owner_changes_and_expiry_fence_one_shot(shot,usd_wire,monkeypatch,stage,mutation):
    from backend.app.providers.amazon.clair_offline import OfflineClairHTTP
    w=shot;job=w.approve();consent(w,job)
    def change():
        if mutation=='cancel':consent(w,job,enabled=False)
        else:
            with w.databases.migration.begin() as c:
                if mutation=='disable':c.execute(update(db.User).where(db.User.id==w.watch.users[0]).values(status='DISABLED'))
                elif mutation=='label':c.execute(update(db.UserSubscription).where(db.UserSubscription.id==w.sub).values(label='Changed'))
                elif mutation=='global_pause':
                    c.execute(db.UserSettings.__table__.insert().values(user_id=w.watch.users[0],paused=True))
                else:
                    c.execute(text("UPDATE stocktracker.clair_one_shot_authorizations SET approved_at=approved_at-interval '1 hour',expires_at=expires_at-interval '1 hour',consented_at=consented_at-interval '1 hour' WHERE job_id=:id"),{'id':job})
    if stage=='before_claim':
        change();assert w.jobs.claim_one_shot(job) is None
    else:
        claim=w.jobs.claim_one_shot(job);original=OfflineClairHTTP._send_once
        async def after(*args):
            raw=await original(*args);change();return raw
        monkeypatch.setattr(OfflineClairHTTP,'_send_once',after)
        assert execute(w,claim,response(w,w.stream)).status=='REJECTED'
        assert w.quota.ledger.reserve('clair',claim.request_id).state=='CHARGED'
    assert not attempts(w)


def test_application_cannot_forge_or_rebind_operator_authorization(shot):
    w=shot;job=w.approve()
    for statement in [update(Authorization).where(Authorization.job_id==job).values(owner_id=w.watch.users[1]),
                      delete(Authorization).where(Authorization.job_id==job),
                      Authorization.__table__.insert().values(job_id=uuid4())]:
        with pytest.raises(ProgrammingError):
            with w.databases.application.begin() as c:c.execute(statement)


def test_unknown_billing_is_retained_and_no_second_attempt_can_be_created(shot,usd_wire):
    from backend.app.providers.amazon.transport import HTTPResponse
    w=shot;job=w.approve();consent(w,job);claim=w.jobs.claim_one_shot(job)
    assert execute(w,claim,HTTPResponse(b'{}',status=504)).status=='PERSISTED'
    assert attempts(w)[0].availability=='UNKNOWN'
    assert w.quota.ledger.reserve('clair',claim.request_id).state=='UNCERTAIN'
    with pytest.raises(JobDenied):w.approve()


def test_observation_failure_rolls_back_only_persistence_never_debit(shot,usd_wire):
    w=shot;job=w.approve();consent(w,job);claim=w.jobs.claim_one_shot(job)
    def fail(session,*args):
        if any(isinstance(row,db.StockCheckAttempt) for row in session.new):raise RuntimeError('Synthetic atomic failure')
    event.listen(Session,'before_flush',fail)
    try:
        with pytest.raises(RuntimeError):execute(w,claim,response(w,w.stream))
    finally:event.remove(Session,'before_flush',fail)
    assert not attempts(w)
    assert w.quota.ledger.reserve('clair',claim.request_id).state=='CHARGED'
    assert execute(w,claim,response(w,w.stream)).status=='NOT_DISPATCHED'


def test_concurrent_claims_and_restarts_consume_only_one_exact_attempt(shot):
    w=shot;job=w.approve();consent(w,job)
    def claim(_):
        with ProviderChecks(w.databases.app_target) as peer:return peer.claim_one_shot(job)
    with ThreadPoolExecutor(max_workers=4) as pool:claims=list(pool.map(claim,range(4)))
    assert len([c for c in claims if c])==1
    assert next(c for c in claims if c).job_id==job


@pytest.mark.parametrize('dispatched',[False,True])
def test_expired_claim_recovery_never_replays_approved_one_shot(shot,dispatched):
    w=shot;job=w.approve();consent(w,job);claim=w.jobs.claim_one_shot(job)
    if dispatched:
        w.quota.ledger.reserve('clair',claim.request_id)
        assert w.jobs.record_execution_intent(claim)
        assert w.quota.ledger.begin_provider_dispatch('clair',claim.request_id,w.jobs.pinned_revision(claim))
    with w.databases.migration.begin() as c:
        c.execute(text("UPDATE stocktracker.real_check_jobs SET claimed_at=claimed_at-interval '1 hour',lease_expires_at=lease_expires_at-interval '1 hour',dispatch_intent_at=dispatch_intent_at-interval '1 hour' WHERE id=:id"),{'id':job})
    assert w.jobs.execution_request(claim) is None
    w.jobs.recover()
    assert w.jobs.claim_one_shot(job) is None and w.jobs.claim_execution() is None
    with Session(w.databases.application) as s:
        assert s.get(RealCheckJob,job).state==('RECONCILE' if dispatched else 'CANCELED')
    if dispatched:assert w.quota.ledger.reserve('clair',claim.request_id).state=='UNCERTAIN'


@pytest.mark.parametrize('action',['stop','replace'])
def test_revision_pinning_rejects_operator_change_before_dispatch(shot,usd_wire,action):
    w=shot;job=w.approve();consent(w,job);claim=w.jobs.claim_one_shot(job)
    if action=='stop':stop_execution(w.databases.migration_target,'clair')
    else:
        with w.databases.migration.begin() as c:
            c.execute(update(ProviderExecutionControl).where(ProviderExecutionControl.provider_id=='clair').values(revision=uuid4()))
    assert execute(w,claim,response(w,w.stream)).status=='NOT_DISPATCHED'
    assert not attempts(w) and w.quota.ledger.balance('clair').used==0


def test_local_cookie_csrf_consent_and_private_history_are_separate_from_preview(shot,usd_wire):
    import secrets
    from fastapi.testclient import TestClient
    from backend.app.main import create_app
    from backend.app.browser.config import BrowserSettings
    from backend.app.browser.security import SESSION_COOKIE
    origin='https://localhost:5173';w=shot;job=w.approve()
    app=create_app(database_settings=w.databases.app_target.settings,auth_settings=AuthSettings(),
        browser_settings=BrowserSettings(origin,secrets.token_bytes(64)),tracking_preview=True,clair_private=True)
    path=f'/api/watchlist/{w.sub}/clair-private/consent'
    with TestClient(app,base_url=origin,client=('127.0.0.1',50000)) as client:
        client.cookies.set(SESSION_COOKIE,w.watch.tokens[0])
        body={'job_id':str(job)}
        assert client.post(path,headers={'Origin':origin},json=body).status_code==403
        proof=client.get('/api/browser/auth/csrf',headers={'Origin':origin,'X-StockTracker-CSRF':'bootstrap'}).json()['csrf_token']
        headers={'Origin':origin,'X-CSRF-Token':proof}
        r=client.post(path,headers=headers,json=body)
        assert r.status_code==200 and r.json()['state']=='CONSENTED'
        assert 'claim' not in r.text and 'token' not in r.text
        assert client.post(path,headers=headers,json=body|{'owner':str(w.watch.users[1])}).status_code==422
        assert client.post(path+'?enable=true',headers=headers,json=body).status_code==422
        claim=w.jobs.claim_one_shot(job)
        assert execute(w,claim,response(w,w.stream)).status=='PERSISTED'
        hp=f'/api/watchlist/{w.sub}/clair-private/history?stream_id={w.stream}'
        # Fixture provider jobs never become native data merely by visiting this route.
        r=client.get(hp);assert r.status_code==200 and r.json()['items']==[] and r.json()['snapshot_sequence']==0
        # Test-only migration-role synthetic native label validates the private
        # projection, not actual provenance or a genuine provider request.
        with w.databases.migration.begin() as c:
            c.execute(update(RealCheckJob).where(RealCheckJob.id==job).values(source_origin='NATIVE_HTTPS'))
        r=client.get(hp);assert r.status_code==200
        data=r.json();assert data['source_origin']=='NATIVE_HTTPS' and data['automatic_monitoring'] is False
        assert len(data['items'])==1 and data['items'][0]['price']['currency']=='INR'
        assert not any(k in r.text for k in ('image_url','title','rating','Bearer','claim_digest'))
        assert client.get(hp+'&limit=101').status_code==422
        assert client.get(hp+'&limit=1&limit=2').status_code==422
        assert client.get(hp,headers={'Origin':'https://evil.invalid'}).status_code==403
        client.cookies.set(SESSION_COOKIE,w.watch.tokens[1])
        assert client.get(hp).status_code==404
        second=w.watch.call('post','/api/watchlist/amazon',who=1,json={'input':'B0GQTSHLLR','country':'in','pin':'700001'})
        assert second.status_code==201
        other=client.get(f"/api/watchlist/{second.json()['subscription_id']}/clair-private/history?stream_id={w.stream}")
        assert other.status_code==200 and other.json()['items']==[] and other.json()['snapshot_sequence']==0


def test_bound_approval_cannot_change_identity_window_or_lease(shot):
    w=shot
    for change in [{'stream_id':uuid4()},{'window_id':uuid4()},{'approval_revision':uuid4()},
                   {'expires_at':w.quota.policy.verified_until+timedelta(seconds=1)}]:
        with pytest.raises((ValueError,QuotaDenied,JobDenied)):w.approve(**change)
    job=w.approve();consent(w,job)
    with pytest.raises(ValueError):w.jobs.claim_one_shot(job,lease_seconds=74)


@pytest.mark.parametrize('defect',['asin','pin','currency','availability'])
def test_invalid_evidence_never_becomes_confirmed_stock(shot,usd_wire,defect):
    from backend.app.providers.amazon.transport import HTTPResponse
    w=shot;job=w.approve();consent(w,job);claim=w.jobs.claim_one_shot(job)
    payload=json.loads(response(w,w.stream).body)
    if defect=='asin':payload['product']['asin']='B0DRD8D59Z'
    elif defect=='pin':payload['product']['delivery_location']='Delhi 110001'
    elif defect=='currency':payload['product']['currency']='USD'
    else:payload['product']['availability']=None
    assert execute(w,claim,HTTPResponse(json.dumps(payload).encode())).status=='PERSISTED'
    row=attempts(w)[0]
    assert row.availability=='UNKNOWN' and row.price_amount is None and row.verified_pin is None
    assert w.quota.ledger.reserve('clair',claim.request_id).state=='CHARGED'


def test_coroutine_cancellation_preserves_uncertain_charge_and_never_replays(shot,usd_wire,monkeypatch):
    from backend.app.providers.amazon.clair_offline import OfflineClairHTTP
    w=shot;job=w.approve();consent(w,job);claim=w.jobs.claim_one_shot(job)
    async def canceled(*args):raise asyncio.CancelledError()
    monkeypatch.setattr(OfflineClairHTTP,'_send_once',canceled)
    with pytest.raises(asyncio.CancelledError):execute(w,claim,response(w,w.stream))
    assert not attempts(w)
    assert w.quota.ledger.reserve('clair',claim.request_id).state=='UNCERTAIN'
    assert execute(w,claim,response(w,w.stream)).status=='NOT_DISPATCHED'


def test_approval_job_creation_is_atomic_on_commit_failure(shot):
    from backend.app.real_checks import one_shot
    w=shot;original=one_shot.build_engine
    engines=[]
    def engine(settings):
        value=original(settings);engines.append(value)
        def fail(connection):raise __import__('sqlalchemy').exc.SQLAlchemyError('Synthetic commit failure')
        event.listen(value,'commit',fail,once=True)
        return value
    from unittest.mock import patch
    with patch.object(one_shot,'build_engine',engine):
        with pytest.raises(JobDenied,match='ONE_SHOT_DATABASE_UNAVAILABLE'):w.approve()
    with Session(w.databases.application) as s:
        assert s.scalar(select(func.count()).select_from(Authorization))==0
        assert s.scalar(select(func.count()).select_from(RealCheckJob))==0


def test_private_history_bounds_all_cohorts_before_owner_aggregate(shot,usd_wire):
    from backend.app.observations.price_reader import PriceHistoryReader
    from backend.app.observations.price_history import PrivateNativeOrigin
    w=shot;job=w.approve();consent(w,job);claim=w.jobs.claim_one_shot(job)
    assert execute(w,claim,response(w,w.stream)).status=='PERSISTED'
    with Session(w.databases.application) as s,s.begin():
        row=s.scalar(select(db.StockCheckAttempt).where(db.StockCheckAttempt.stream_id==w.stream))
        values={c.name:getattr(row,c.name) for c in db.StockCheckAttempt.__table__.columns}
        s.add(db.StockCheckAttempt(**(values|{'id':uuid4(),'real_job_id':None,'stream_sequence':2})))
    reader=PriceHistoryReader(w.auth)
    with pytest.raises(AuthFailure) as err:
        reader.history(w.watch.tokens[0],w.sub,w.stream,origin=PrivateNativeOrigin.NATIVE_HTTPS,max_snapshot_rows=1)
    assert err.value.status==413
    with pytest.raises(AuthFailure) as err:
        reader.history(w.watch.tokens[0],w.sub,w.stream,origin=PrivateNativeOrigin.NATIVE_HTTPS)
    assert err.value.status==422
