"""All authorities, jobs, responses and consent in the guarded test DB are synthetic."""
from datetime import timedelta
from uuid import uuid4
import pytest
from sqlalchemy import select,func,delete,update,text
from sqlalchemy.orm import Session
from backend.app.auth.service import AuthFailure
from backend.app.quotas.service import QuotaDenied
from backend.app.quotas.controls import stop_execution
from backend.app.real_checks.models import RealCheckJob as Job
from backend.app.real_checks.one_shot_models import ClairOneShotAuthorization as Authorization
from backend.app.quotas.models import ProviderQuotaReservation as Debit
from backend.app.events.tracking_models import TrackingAlertDecision as Decision,TrackingAlertPreference as Preference
from backend.app.database import models as db
from backend.app.real_checks.controlled_recurring import RecurringApproval,approve_recurring,RecurringConsent,OfflineRecurring
from backend.app.real_checks.recurring_models import MonitoringGrant,MonitoringGrantJob
from backend.tests.integration.test_clair_one_shot_postgresql import shot,amazon,watch,quota
from backend.tests.integration.test_recurring_checks_postgresql import response,local_database_only
from backend.tests.integration.test_clair_usd_postgresql import usd_wire

pytestmark=pytest.mark.db_integration


@pytest.fixture
def recurring(shot):
    w=shot
    try:yield w
    finally:
        with w.databases.migration.begin() as c:
            from backend.app.real_checks.models import RealCheckBeneficiary
            c.execute(delete(Decision).where(Decision.recipient_id.in_(w.watch.users)))
            c.execute(delete(Preference).where(Preference.recipient_id.in_(w.watch.users)))
            ids=select(MonitoringGrant.id).where(MonitoringGrant.owner_id.in_(w.watch.users))
            jobs=list(c.scalars(select(MonitoringGrantJob.job_id).where(MonitoringGrantJob.grant_id.in_(ids))))
            c.execute(delete(MonitoringGrantJob).where(MonitoringGrantJob.grant_id.in_(ids)))
            c.execute(delete(db.StockCheckAttempt).where(db.StockCheckAttempt.real_job_id.in_(jobs)))
            c.execute(delete(RealCheckBeneficiary).where(RealCheckBeneficiary.job_id.in_(jobs)))
            c.execute(delete(Authorization).where(Authorization.job_id.in_(jobs)))
            c.execute(delete(Job).where(Job.id.in_(jobs)))
            c.execute(delete(MonitoringGrant).where(MonitoringGrant.id.in_(ids)))


def grant(w,**changes):
    from backend.app.quotas.controls import ProviderExecutionControl
    with w.databases.application.connect() as c:
        now=c.scalar(select(func.clock_timestamp()))
        window,revision=c.execute(select(ProviderExecutionControl.window_id,ProviderExecutionControl.revision).where(ProviderExecutionControl.provider_id=='clair')).one()
    data=dict(owner_id=w.watch.users[0],subscription_id=w.sub,stream_id=w.stream,window_id=window,
        approval_revision=revision,evidence_id=uuid4(),expires_at=now+timedelta(minutes=5),max_checks=2,interval_seconds=90)
    return approve_recurring(w.databases.migration_target,RecurringApproval(**(data|changes)))


def test_owner_consent_is_separate_finite_and_revocable(recurring):
    w=recurring;identifier=grant(w);service=RecurringConsent(w.auth)
    with OfflineRecurring(w.databases.app_target,w.databases.migration_target) as coordinator:
        assert coordinator.admit(identifier) is None
        consent=service.set(w.watch.tokens[0],w.sub,identifier,enabled=True)
        assert consent['state']=='READY' and consent['live_execution_enabled'] is False
        job=coordinator.admit(identifier);assert job is not None
        assert coordinator.admit(identifier)==job
        result=service.set(w.watch.tokens[0],w.sub,identifier,enabled=False)
        assert result['state']=='REVOKED' and coordinator.claim(identifier) is None
    with w.databases.application.connect() as c:
        assert c.scalar(select(db.UserSubscription.status).where(db.UserSubscription.id==w.sub))=='PAUSED'


def age_synthetic_cycle(w):
    """Guarded fixture-only passage of time, preserving all timestamp orderings."""
    assert w.databases.migration_target.database=='stocktracker_v2_test'
    from backend.app.quotas.controls import ProviderExecutionControl
    from backend.app.quotas.models import ProviderQuotaWindow
    delta=text("interval '100 seconds'")
    with w.databases.migration.begin() as c:
        for model,names,where in [
            (GrantModel:=MonitoringGrant,['approved_at','consented_at'],GrantModel.subscription_id==w.sub),
            (Authorization,['approved_at','consented_at'],Authorization.subscription_id==w.sub),
            (Job,['created_at','claimed_at','lease_expires_at','dispatch_intent_at','finished_at'],Job.stream_id==w.stream),
            (db.StockCheckAttempt,['check_started_at','check_completed_at','observed_at'],db.StockCheckAttempt.stream_id==w.stream),
            (Debit,['created_at','dispatched_at','settled_at'],Debit.provider_id=='clair'),
            (ProviderExecutionControl,['approved_at'],ProviderExecutionControl.provider_id=='clair'),
            (ProviderQuotaWindow,['verified_at'],ProviderQuotaWindow.provider_id=='clair')]:
            c.execute(update(model).where(where).values(**{name:getattr(model,name)-delta for name in names}))


def run(w,coordinator,g,usd_wire,state='AVAILABLE',amount=4400):
    import asyncio,json
    from decimal import Decimal
    from backend.app.providers.amazon.transport import HTTPResponse
    usd_wire[0]=('X-Balance-Remaining-USD',format(Decimal(1000000-w.quota.ledger.balance('clair').used-11500)/1000000,'f'))
    raw=HTTPResponse(b'{}') if state=='UNKNOWN' else response(w,w.stream,state)
    if state=='AVAILABLE':
        payload=json.loads(raw.body);payload['product']['price']=amount;payload['product']['price_text']=None
        raw=HTTPResponse(json.dumps(payload).encode())
    return asyncio.run(coordinator.run_once(g,raw))


def test_two_cycles_persist_prices_and_target_decisions_without_live_delivery(recurring,usd_wire):
    from decimal import Decimal
    from backend.app.events.tracking_preferences import TrackingAlertPreferences
    from backend.app.providers import Price
    w=recurring;g=grant(w)
    TrackingAlertPreferences(w.auth).configure(w.watch.tokens[0],w.sub,w.stream,target=Price(Decimal('4300'),'INR',False),restock_enabled=True)
    RecurringConsent(w.auth).set(w.watch.tokens[0],w.sub,g,enabled=True)
    with OfflineRecurring(w.databases.app_target,w.databases.migration_target) as coordinator:
        assert run(w,coordinator,g,usd_wire).status=='PERSISTED'
        assert coordinator.admit(g) is None  # actual due/rate gates, no sleep/retry
        age_synthetic_cycle(w)
        assert run(w,coordinator,g,usd_wire,amount=4299).status=='PERSISTED'
        assert coordinator.admit(g) is None  # finite count exhausted forever
    with Session(w.databases.application) as s:
        assert s.scalars(select(Decision.kind).order_by(Decision.triggering_sequence)).all()==['NO_ALERT','TARGET_PRICE']
        assert all(not d.delivery_allowed and d.origin=='OFFLINE_FIXTURE' for d in s.scalars(select(Decision)))
        assert s.scalar(select(func.count()).select_from(db.NotificationOutbox))==0
        assert s.get(db.UserSubscription,w.sub).status=='PAUSED' and s.get(db.UserSubscription,w.sub).next_check_at==w.due
        assert s.scalar(select(func.sum(Debit.units)))==23000
        assert s.scalars(select(Debit.state)).all()==['CHARGED','CHARGED']


@pytest.mark.parametrize('mutation',['expired','revoke','stop','owner_disabled','settings_changed','stream_changed'])
def test_grant_changes_fence_claims_and_never_debit(recurring,mutation):
    w=recurring;g=grant(w);service=RecurringConsent(w.auth);service.set(w.watch.tokens[0],w.sub,g,enabled=True)
    with OfflineRecurring(w.databases.app_target,w.databases.migration_target) as coordinator:
        job=coordinator.admit(g)
        if mutation=='revoke':service.set(w.watch.tokens[0],w.sub,g,enabled=False)
        elif mutation=='stop':stop_execution(w.databases.migration_target,'clair')
        else:
            with w.databases.migration.begin() as c:
                if mutation=='expired':c.execute(update(MonitoringGrant).where(MonitoringGrant.id==g).values(approved_at=MonitoringGrant.approved_at-text("interval '9 minutes'"),consented_at=MonitoringGrant.consented_at-text("interval '9 minutes'"),expires_at=func.clock_timestamp()-text("interval '1 second'")))
                elif mutation=='owner_disabled':c.execute(update(db.User).where(db.User.id==w.watch.users[0]).values(status='DISABLED'))
                elif mutation=='settings_changed':c.execute(update(db.UserSubscription).where(db.UserSubscription.id==w.sub).values(label='[SIMULATED] changed'))
                else:
                    # A different legitimate PIN stream cannot replace the approved context.
                    result=w.watch.call('post','/api/watchlist/amazon',json={'input':'B0GQTSHLLR','country':'in','pin':'110001'})
                    from uuid import UUID
                    other=c.scalar(select(db.ObservationStream.id).join(db.UserSubscription,db.UserSubscription.product_id==db.ObservationStream.product_id).where(db.UserSubscription.id==UUID(result.json()['subscription_id'])))
                    c.execute(update(MonitoringGrant).where(MonitoringGrant.id==g).values(stream_id=other))
        assert coordinator.claim(g) is None
    with w.databases.application.connect() as c:assert c.scalar(select(func.count()).select_from(Debit))==0


def test_foreign_owner_and_exhausted_budget_cannot_consent_or_claim(recurring):
    w=recurring;g=grant(w);service=RecurringConsent(w.auth)
    with pytest.raises(AuthFailure) as err:service.set(w.watch.tokens[1],w.sub,g,enabled=True)
    assert err.value.status==404
    from backend.app.quotas.models import ProviderQuotaWindow
    with w.databases.migration.begin() as c:
        c.execute(update(ProviderQuotaWindow).where(ProviderQuotaWindow.provider_id=='clair').values(cap=11500))
    with pytest.raises(AuthFailure):service.set(w.watch.tokens[0],w.sub,g,enabled=True)


def test_concurrent_admission_and_claim_burn_only_one_slot(recurring):
    from concurrent.futures import ThreadPoolExecutor
    w=recurring;g=grant(w);RecurringConsent(w.auth).set(w.watch.tokens[0],w.sub,g,enabled=True)
    with OfflineRecurring(w.databases.app_target,w.databases.migration_target) as coordinator:
        with ThreadPoolExecutor(max_workers=2) as pool:jobs=list(pool.map(coordinator.admit,[g,g]))
        assert jobs[0]==jobs[1] and jobs[0] is not None
        with ThreadPoolExecutor(max_workers=2) as pool:claims=list(pool.map(coordinator.claim,[g,g]))
        assert sum(c is not None for c in claims)==1
    with w.databases.application.connect() as c:assert c.scalar(select(func.count()).select_from(MonitoringGrantJob))==1


@pytest.mark.parametrize('previous',['UNKNOWN','UNAVAILABLE'])
def test_unknown_halts_and_unavailable_can_form_only_a_confirmed_restock(recurring,usd_wire,previous):
    from backend.app.events.tracking_preferences import TrackingAlertPreferences
    w=recurring;g=grant(w)
    TrackingAlertPreferences(w.auth).configure(w.watch.tokens[0],w.sub,w.stream,target=None,restock_enabled=True)
    RecurringConsent(w.auth).set(w.watch.tokens[0],w.sub,g,enabled=True)
    with OfflineRecurring(w.databases.app_target,w.databases.migration_target) as coordinator:
        assert run(w,coordinator,g,usd_wire,state=previous).status=='PERSISTED'
        age_synthetic_cycle(w)
        outcome=run(w,coordinator,g,usd_wire,state='AVAILABLE',amount=4299)
        assert (outcome is None) is (previous=='UNKNOWN')
    with w.databases.application.connect() as c:
        kinds=c.scalars(select(Decision.kind).order_by(Decision.triggering_sequence)).all()
        assert kinds==(['NO_ALERT'] if previous=='UNKNOWN' else ['NO_ALERT','RESTOCK'])
        assert c.scalar(select(func.count()).select_from(db.NotificationOutbox))==0


def test_uncertain_debit_is_retained_and_cannot_fund_another_cycle(recurring,usd_wire):
    w=recurring;g=grant(w);RecurringConsent(w.auth).set(w.watch.tokens[0],w.sub,g,enabled=True)
    usd_wire[1]=('X-Request-Cost-USD','invalid')
    with OfflineRecurring(w.databases.app_target,w.databases.migration_target) as coordinator:
        assert run(w,coordinator,g,usd_wire).status=='PERSISTED'
        age_synthetic_cycle(w);assert coordinator.admit(g) is None
    with w.databases.application.connect() as c:
        assert c.scalar(select(Debit.state))=='UNCERTAIN'
        assert c.scalar(select(Debit.units))==11500
        assert c.scalar(select(db.StockCheckAttempt.availability))=='UNKNOWN'


@pytest.mark.parametrize('event',['cancel','stop'])
def test_revocation_during_fixture_processing_preserves_debit_but_rejects_observation(recurring,usd_wire,monkeypatch,event):
    from backend.app.providers.amazon.clair_offline import OfflineClairHTTP
    w=recurring;g=grant(w);service=RecurringConsent(w.auth);service.set(w.watch.tokens[0],w.sub,g,enabled=True)
    original=OfflineClairHTTP._send_once
    async def revoked(*args):
        raw=await original(*args)
        if event=='cancel':service.set(w.watch.tokens[0],w.sub,g,enabled=False)
        else:stop_execution(w.databases.migration_target,'clair')
        return raw
    monkeypatch.setattr(OfflineClairHTTP,'_send_once',revoked)
    with OfflineRecurring(w.databases.app_target,w.databases.migration_target) as coordinator:
        assert run(w,coordinator,g,usd_wire).status=='REJECTED'
        assert coordinator.admit(g) is None
    with w.databases.application.connect() as c:
        assert c.scalar(select(Debit.units))==11500 and c.scalar(select(Debit.state)) in {'CHARGED','UNCERTAIN'}
        assert c.scalar(select(func.count()).select_from(db.StockCheckAttempt))==0


def test_atomic_alert_failure_does_not_refund_or_admit_a_new_attempt(recurring,usd_wire,monkeypatch):
    from backend.app.events import tracking_storage
    w=recurring;g=grant(w);RecurringConsent(w.auth).set(w.watch.tokens[0],w.sub,g,enabled=True)
    def fail(*args,**kwargs):raise RuntimeError('Synthetic atomic rollback')
    monkeypatch.setattr(tracking_storage,'record_decisions',fail)
    with OfflineRecurring(w.databases.app_target,w.databases.migration_target) as coordinator:
        with pytest.raises(RuntimeError,match='Synthetic atomic rollback'):run(w,coordinator,g,usd_wire)
        assert coordinator.admit(g) is None
    with w.databases.application.connect() as c:
        assert c.scalar(select(Debit.state))=='CHARGED'
        assert c.scalar(select(func.count()).select_from(db.StockCheckAttempt))==0
        assert c.scalar(select(func.count()).select_from(Decision))==0


@pytest.mark.parametrize('remaining,allowed',[(90,True),(89.999,False),(0,False)])
def test_exact_lease_cutoff_cannot_be_extended(recurring,monkeypatch,remaining,allowed):
    from backend.app.real_checks.provider_execution import ProviderChecks
    w=recurring;g=grant(w);RecurringConsent(w.auth).set(w.watch.tokens[0],w.sub,g,enabled=True)
    with OfflineRecurring(w.databases.app_target,w.databases.migration_target) as coordinator:
        coordinator.admit(g)
        with w.databases.application.connect() as c:expires=c.scalar(select(MonitoringGrant.expires_at).where(MonitoringGrant.id==g))
        monkeypatch.setattr(ProviderChecks,'_now',staticmethod(lambda s:expires-timedelta(seconds=remaining)))
        assert (coordinator.claim(g) is not None) is allowed


def test_immutable_application_privileges_and_root_consent_are_preserved(recurring):
    from sqlalchemy.exc import ProgrammingError
    w=recurring;g=grant(w);service=RecurringConsent(w.auth);service.set(w.watch.tokens[0],w.sub,g,enabled=True)
    with w.databases.application.connect() as c:consented=c.scalar(select(MonitoringGrant.consented_at).where(MonitoringGrant.id==g))
    service.set(w.watch.tokens[0],w.sub,g,enabled=True)
    service.set(w.watch.tokens[0],w.sub,g,enabled=False)
    service.set(w.watch.tokens[0],w.sub,g,enabled=False)
    with pytest.raises(AuthFailure):service.set(w.watch.tokens[0],w.sub,g,enabled=True)
    with w.databases.application.connect() as c:assert c.scalar(select(MonitoringGrant.consented_at).where(MonitoringGrant.id==g))==consented
    for column,value in [('max_checks',3),('expires_at',func.clock_timestamp()+text("interval '1 hour'"))]:
        with pytest.raises(ProgrammingError):
            with w.databases.application.begin() as c:c.execute(update(MonitoringGrant).where(MonitoringGrant.id==g).values(**{column:value}))
    with pytest.raises(ProgrammingError):
        with w.databases.application.begin() as c:c.execute(delete(MonitoringGrant).where(MonitoringGrant.id==g))


def test_private_consent_api_is_csrf_protected_strict_and_owner_scoped(recurring):
    from backend.tests.integration.test_private_alerts_postgresql import private_client,put
    from backend.app.browser.security import SESSION_COOKIE
    w=recurring;g=grant(w);url=f'/api/monitoring-private/subscriptions/{w.sub}/recurring'
    with private_client(w) as c:
        c.cookies.set(SESSION_COOKIE,w.watch.tokens[0]);result=c.get(url)
        assert result.status_code==200,result.json().get('detail')
        assert result.json()['items'][0]['state']=='CONSENT_REQUIRED'
        assert c.put(url+'/'+str(g),json={'enabled':True}).status_code==403
        assert put(c,url+'/'+str(g),{'enabled':'yes'}).status_code==422
        assert put(c,url+'/'+str(g),{'enabled':True,'fund':True}).status_code==422
        assert put(c,url+'/'+str(g),{'enabled':True}).json()['state']=='READY'
        c.cookies.set(SESSION_COOKIE,w.watch.tokens[1]);assert c.get(url).status_code==404
        assert put(c,url+'/'+str(g),{'enabled':False}).status_code==404
        c.cookies.set(SESSION_COOKIE,w.watch.tokens[0]);assert put(c,url+'/'+str(g),{'enabled':False}).json()['state']=='REVOKED'


def test_fair_selection_skips_revoked_plans_and_serializes_provider_work(recurring):
    from uuid import UUID
    w=recurring;g=grant(w)
    other=w.watch.call('post','/api/watchlist/amazon',who=1,json={'input':'B0GQTSHLLR','country':'in','pin':'110001'})
    sid=UUID(other.json()['subscription_id'])
    with w.databases.application.connect() as c:
        stream=c.scalar(select(db.ObservationStream.id).join(db.UserSubscription,db.UserSubscription.product_id==db.ObservationStream.product_id).where(db.UserSubscription.id==sid))
    second=grant(w,owner_id=w.watch.users[1],subscription_id=sid,stream_id=stream,max_checks=1)
    service=RecurringConsent(w.auth);service.set(w.watch.tokens[0],w.sub,g,enabled=True);service.set(w.watch.tokens[1],sid,second,enabled=True)
    with OfflineRecurring(w.databases.app_target,w.databases.migration_target) as coordinator:
        claim=coordinator.claim_next();assert claim is not None and claim.stream_id==w.stream
        assert coordinator.claim_next() is None  # cross-stream provider overlap denied
        service.set(w.watch.tokens[0],w.sub,g,enabled=False)
        next_claim=coordinator.claim_next();assert next_claim is not None and next_claim.stream_id==stream


def test_real_child_process_crash_leaves_a_fenced_non_retryable_slot(recurring):
    import subprocess,sys
    w=recurring;g=grant(w);RecurringConsent(w.auth).set(w.watch.tokens[0],w.sub,g,enabled=True)
    with OfflineRecurring(w.databases.app_target,w.databases.migration_target) as coordinator:job=coordinator.admit(g)
    script='''import os,sys
from uuid import UUID
from backend.app.database import migrations as m
from backend.app.real_checks.controlled_recurring import OfflineRecurring
with OfflineRecurring(m.load_target('test','application',env_file=m.ROOT/'.env'),m.load_target('test','migration',env_file=m.ROOT/'.env')) as c:
    claim=c.claim(UUID(sys.argv[1]))
    os._exit(23 if claim else 24)
'''
    result=subprocess.run([sys.executable,'-B','-c',script,str(g)],capture_output=True,timeout=30)
    assert result.returncode==23 and result.stdout==result.stderr==b''
    with w.databases.application.connect() as c:
        assert c.scalar(select(Job.generation).where(Job.id==job))==1
        assert c.scalar(select(func.count()).select_from(Debit))==0
    with w.databases.migration.begin() as c:
        c.execute(update(Job).where(Job.id==job).values(created_at=Job.created_at-text("interval '100 seconds'"),claimed_at=Job.claimed_at-text("interval '100 seconds'"),lease_expires_at=Job.lease_expires_at-text("interval '100 seconds'")))
    with OfflineRecurring(w.databases.app_target,w.databases.migration_target) as coordinator:
        assert coordinator.claim(g) is None and coordinator.admit(g) is None
