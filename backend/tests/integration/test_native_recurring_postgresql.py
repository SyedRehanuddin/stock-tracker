"""Fictional native-cohort pilot evidence on the guarded TEST DB only."""
import asyncio
from datetime import timedelta
from uuid import uuid4
import pytest
from sqlalchemy import select,update,func,delete,text
from backend.app.database import models as db
from backend.app.quotas.controls import ProviderExecutionControl as Control,stop_execution
from backend.app.quotas.models import ProviderQuotaWindow as Window,ProviderQuotaReservation as Debit
from backend.app.real_checks.models import RealCheckJob as Job
from backend.app.real_checks.one_shot_models import ClairOneShotAuthorization as Authorization
from backend.app.real_checks.provider_execution import ProviderChecks
from backend.app.real_checks.recurring_models import MonitoringGrant as Grant,MonitoringGrantJob as Link
from backend.app.real_checks.controlled_recurring import (NativeRecurringApproval,approve_native_recurring,
    NativeRecurring,RecurringConsent,OfflineRecurring)
from backend.app.real_checks.service import JobDenied
from backend.app.auth.service import AuthFailure
from backend.app.quotas.service import QuotaDenied
from backend.app.events.tracking_models import TrackingAlertDecision as Decision,TrackingAlertPreference as Preference
from backend.tests.integration.test_controlled_recurring_postgresql import recurring,age_synthetic_cycle,run
from backend.tests.integration.test_clair_one_shot_postgresql import shot,amazon,watch,quota
from backend.tests.integration.test_clair_usd_postgresql import usd_wire
from backend.tests.integration.test_recurring_checks_postgresql import local_database_only,response

pytestmark=pytest.mark.db_integration


def native_grant(w,**changes):
    from backend.app.real_checks.monitoring_readiness import MonitoringReadiness
    from backend.app.settings.schemas import TrackingPatch
    MonitoringReadiness(w.auth).interval(w.watch.tokens[0],w.sub,TrackingPatch(interval_seconds=300))
    with w.databases.migration.begin() as c:
        now=c.scalar(select(func.clock_timestamp()))
        control=c.execute(select(Control.__table__).where(Control.provider_id=='clair')).mappings().one()
        c.execute(update(Window).where(Window.id==control['window_id']).values(cap=23000))
        interval=c.scalar(select(db.UserSubscription.check_interval_seconds).where(db.UserSubscription.id==w.sub))
    values=dict(owner_id=w.watch.users[0],subscription_id=w.sub,stream_id=w.stream,
        window_id=control['window_id'],approval_revision=control['revision'],evidence_id=control['evidence_id'],
        expires_at=now+timedelta(minutes=5),max_checks=2,interval_seconds=max(90,interval))
    return approve_native_recurring(w.databases.migration_target,NativeRecurringApproval(**(values|changes)))


@pytest.fixture
def native_pilot(recurring,monkeypatch):
    assert recurring.databases.app_target.database=='stocktracker_v2_test'
    # Existing native-contract test pattern: native-shaped rows only in TEST;
    # the concrete executor still requires OfflineClairHTTP there, never a key.
    monkeypatch.setattr(ProviderChecks,'_source_origin',lambda self:'NATIVE_HTTPS')
    return recurring


def test_finite_native_cycles_reuse_queue_and_never_resume_or_send(native_pilot,usd_wire):
    w=native_pilot;g=native_grant(w)
    with NativeRecurring(w.databases.app_target,w.databases.migration_target) as coordinator:
        assert coordinator.admit(g) is None
        RecurringConsent(w.auth).set(w.watch.tokens[0],w.sub,g,enabled=True,native=True)
        assert run(w,coordinator,g,usd_wire).status=='PERSISTED'
        assert coordinator.admit(g) is None
        # Guarded synthetic time passage, preserving every timestamp ordering.
        for _ in range(3):age_synthetic_cycle(w)
        assert run(w,coordinator,g,usd_wire,amount=4299).status=='PERSISTED'
        assert coordinator.admit(g) is None
    with w.databases.application.connect() as c:
        assert c.scalar(select(func.count()).select_from(Link).where(Link.grant_id==g))==2
        assert c.scalar(select(func.sum(Debit.units)))==23000
        assert set(c.scalars(select(Debit.state)))=={'CHARGED'}
        assert set(c.scalars(select(db.StockCheckAttempt.provider_id)))=={'clair'}
        assert c.scalar(select(db.UserSubscription.status).where(db.UserSubscription.id==w.sub))=='PAUSED'
        assert c.scalar(select(db.UserSubscription.next_check_at).where(db.UserSubscription.id==w.sub))==w.due
        assert c.scalar(select(func.count()).select_from(db.NotificationOutbox))==0
        assert all(not row.delivery_allowed for row in c.execute(select(Decision.delivery_allowed)).all())


@pytest.mark.parametrize('case',['consumed_window','wrong_revision','reused_evidence','too_frequent','wrong_cap','stopped'])
def test_native_plan_rejects_reused_or_insufficient_authority(recurring,case):
    w=recurring;changes={}
    if case=='wrong_revision':changes['approval_revision']=uuid4()
    elif case=='too_frequent':changes['interval_seconds']=90
    elif case=='stopped':stop_execution(w.databases.migration_target,'clair')
    elif case=='consumed_window':w.approve()
    elif case=='reused_evidence':
        with w.databases.application.connect() as c:evidence=c.scalar(select(Control.evidence_id).where(Control.provider_id=='clair'))
        w.approve(evidence_id=evidence)
    elif case=='wrong_cap':changes['max_checks']=3
    with pytest.raises((JobDenied,QuotaDenied)) as caught:native_grant(w,**changes)
    assert caught.value is not None
    with w.databases.application.connect() as c:assert c.scalar(select(func.count()).select_from(Grant))==0


def test_native_and_offline_consent_cannot_be_interchanged(native_pilot):
    w=native_pilot;g=native_grant(w)
    with pytest.raises(AuthFailure):RecurringConsent(w.auth).set(w.watch.tokens[1],w.sub,g,enabled=True,native=True)
    with pytest.raises(AuthFailure):RecurringConsent(w.auth).set(w.watch.tokens[0],w.sub,g,enabled=True)
    with OfflineRecurring(w.databases.app_target,w.databases.migration_target) as offline:assert offline.admit(g) is None
    RecurringConsent(w.auth).set(w.watch.tokens[0],w.sub,g,enabled=True,native=True)
    with NativeRecurring(w.databases.app_target,w.databases.migration_target) as pilot:
        job=pilot.admit(g);assert job
        RecurringConsent(w.auth).set(w.watch.tokens[0],w.sub,g,enabled=False,native=True)
        assert pilot.claim(g) is None
    with w.databases.application.connect() as c:
        assert c.scalar(select(Job.state).where(Job.id==job))=='CANCELED'
        assert c.scalar(select(Grant.consented_at).where(Grant.id==g)) is not None
        assert c.scalar(select(func.count()).select_from(Debit))==0


@pytest.mark.parametrize('mutation',['expired','stop','owner_disabled','settings_changed'])
def test_native_link_revalidation_fences_even_direct_one_shot_claims(native_pilot,mutation):
    w=native_pilot;g=native_grant(w);RecurringConsent(w.auth).set(w.watch.tokens[0],w.sub,g,enabled=True,native=True)
    with NativeRecurring(w.databases.app_target,w.databases.migration_target) as pilot:
        job=pilot.admit(g);assert job
        if mutation=='stop':stop_execution(w.databases.migration_target,'clair')
        else:
            with w.databases.migration.begin() as c:
                if mutation=='owner_disabled':c.execute(update(db.User).where(db.User.id==w.watch.users[0]).values(status='DISABLED'))
                elif mutation=='settings_changed':c.execute(update(db.UserSubscription).where(db.UserSubscription.id==w.sub).values(label='[SYNTHETIC] changed'))
                else:c.execute(update(Grant).where(Grant.id==g).values(approved_at=Grant.approved_at-text("interval '10 minutes'"),consented_at=Grant.consented_at-text("interval '10 minutes'"),expires_at=func.clock_timestamp()-text("interval '1 second'")))
        assert w.jobs.claim_one_shot(job) is None


def test_concurrent_native_admission_has_one_slot_and_claim(native_pilot):
    from concurrent.futures import ThreadPoolExecutor
    w=native_pilot;g=native_grant(w);RecurringConsent(w.auth).set(w.watch.tokens[0],w.sub,g,enabled=True,native=True)
    with NativeRecurring(w.databases.app_target,w.databases.migration_target) as pilot:
        with ThreadPoolExecutor(max_workers=2) as pool:ids=list(pool.map(pilot.admit,[g,g]))
        assert ids[0]==ids[1] and ids[0] is not None
        with ThreadPoolExecutor(max_workers=2) as pool:claims=list(pool.map(pilot.claim,[g,g]))
        assert sum(c is not None for c in claims)==1


def test_unknown_native_attempt_stops_future_checks_without_refund(native_pilot,usd_wire):
    w=native_pilot;g=native_grant(w);RecurringConsent(w.auth).set(w.watch.tokens[0],w.sub,g,enabled=True,native=True)
    with NativeRecurring(w.databases.app_target,w.databases.migration_target) as pilot:
        assert run(w,pilot,g,usd_wire,state='UNKNOWN').status=='PERSISTED'
        age_synthetic_cycle(w);assert pilot.admit(g) is None
    with w.databases.application.connect() as c:
        assert c.scalar(select(db.StockCheckAttempt.availability))=='UNKNOWN'
        assert c.scalar(select(Debit.state))=='CHARGED'


def test_native_private_api_keeps_cookie_csrf_owner_and_cohort_boundaries(native_pilot):
    from backend.tests.integration.test_private_alerts_postgresql import private_client,put
    from backend.app.browser.security import SESSION_COOKIE
    from backend.app.main import create_app
    w=native_pilot;g=native_grant(w)
    url=f'/api/monitoring-private/subscriptions/{w.sub}/native-recurring'
    assert not any('/native-recurring' in path for path in create_app().openapi()['paths'])
    with private_client(w) as c:
        assert c.get(url).status_code==401
        c.cookies.set(SESSION_COOKIE,w.watch.tokens[0]);initial=c.get(url)
        assert initial.status_code==200
        value=initial.json();assert value['source_origin']=='NATIVE_HTTPS' and value['offline_only'] is False
        assert value['live_execution_enabled'] is value['automatic_monitoring'] is value['external_delivery_enabled'] is False
        assert value['items'][0]['state']=='CONSENT_REQUIRED'
        assert c.get(url+'?enable=true').status_code==422
        assert c.put(url+'/'+str(g),json={'enabled':True}).status_code==403
        assert put(c,url+'/'+str(g),{'enabled':'yes'}).status_code==422
        assert put(c,url+'/'+str(g),{'enabled':True,'execute':True}).status_code==422
        assert put(c,url+'/'+str(g),{'enabled':True}).json()['state']=='READY'
        assert c.get(url.replace('native-recurring','recurring')).json()['items']==[]
        c.cookies.set(SESSION_COOKIE,w.watch.tokens[1])
        assert c.get(url).status_code==404
        assert put(c,url+'/'+str(g),{'enabled':False}).status_code==404
        c.cookies.set(SESSION_COOKIE,w.watch.tokens[0])
        assert put(c,url+'/'+str(g),{'enabled':False}).json()['state']=='REVOKED'
    with w.databases.application.connect() as c:
        assert c.scalar(select(func.count()).select_from(Job))==0
        assert c.scalar(select(func.count()).select_from(Debit))==0


@pytest.mark.parametrize('event',['cancel','stop','rollback','uncertain'])
def test_native_processing_failure_never_refunds_retries_or_delivers(native_pilot,usd_wire,monkeypatch,event):
    from backend.app.providers.amazon.clair_offline import OfflineClairHTTP
    from backend.app.events import tracking_storage
    w=native_pilot;g=native_grant(w);service=RecurringConsent(w.auth)
    service.set(w.watch.tokens[0],w.sub,g,enabled=True,native=True)
    original=OfflineClairHTTP._send_once
    async def guarded(*args):
        raw=await original(*args)
        if event=='cancel':service.set(w.watch.tokens[0],w.sub,g,enabled=False,native=True)
        elif event=='stop':stop_execution(w.databases.migration_target,'clair')
        return raw
    monkeypatch.setattr(OfflineClairHTTP,'_send_once',guarded)
    if event=='rollback':
        def fail(*args,**kwargs):raise RuntimeError('Synthetic native rollback')
        monkeypatch.setattr(tracking_storage,'record_decisions',fail)
    if event=='uncertain':usd_wire[1]=('X-Request-Cost-USD','invalid')
    with NativeRecurring(w.databases.app_target,w.databases.migration_target) as pilot:
        if event=='rollback':
            with pytest.raises(RuntimeError,match='Synthetic native rollback'):run(w,pilot,g,usd_wire)
        else:
            outcome=run(w,pilot,g,usd_wire)
            assert outcome.status==('REJECTED' if event in {'cancel','stop'} else 'PERSISTED')
        assert pilot.admit(g) is None
    with w.databases.application.connect() as c:
        assert c.scalar(select(Debit.units))==11500
        assert c.scalar(select(Debit.state)) in {'CHARGED','UNCERTAIN'}
        assert c.scalar(select(func.count()).select_from(db.NotificationOutbox))==0
        assert c.scalar(select(func.count()).select_from(db.StockCheckAttempt))==(1 if event=='uncertain' else 0)
        if event=='uncertain':assert c.scalar(select(db.StockCheckAttempt.availability))=='UNKNOWN'


@pytest.mark.parametrize('remaining,allowed',[(90,True),(89.999,False),(0,False)])
def test_native_exact_lease_cutoff_never_extends_authority(native_pilot,monkeypatch,remaining,allowed):
    w=native_pilot;g=native_grant(w);RecurringConsent(w.auth).set(w.watch.tokens[0],w.sub,g,enabled=True,native=True)
    with NativeRecurring(w.databases.app_target,w.databases.migration_target) as pilot:
        assert pilot.admit(g)
        with w.databases.application.connect() as c:expires=c.scalar(select(Grant.expires_at).where(Grant.id==g))
        monkeypatch.setattr(ProviderChecks,'_now',staticmethod(lambda session:expires-timedelta(seconds=remaining)))
        assert (pilot.claim(g) is not None) is allowed


def test_native_first_slot_respects_prior_stream_completion_across_grants(native_pilot,monkeypatch):
    from backend.app.real_checks.controlled_recurring import state_in_session
    from sqlalchemy.orm import Session
    w=native_pilot;g=native_grant(w)
    RecurringConsent(w.auth).set(w.watch.tokens[0],w.sub,g,enabled=True,native=True)
    with w.databases.migration.begin() as c:
        now=c.scalar(select(func.clock_timestamp()))
        updated=c.scalar(select(db.UserSubscription.updated_at).where(db.UserSubscription.id==w.sub))
        previous_end=now-timedelta(seconds=150)
        c.execute(Job.__table__.insert().values(id=uuid4(),stream_id=w.stream,request_id=uuid4(),
            kind='PROVIDER_EXECUTION',source_origin='NATIVE_HTTPS',state='COMPLETED',cycle_number=1,
            generation=1,created_at=now-timedelta(seconds=200),dispatch_intent_at=now-timedelta(seconds=160),
            finished_at=previous_end,sponsor_id=w.watch.users[0],subscription_id=w.sub,subscription_updated_at=updated))
    cutoff=previous_end+timedelta(seconds=300)
    with Session(w.databases.application) as s:
        state,due=state_in_session(s,s.get(Grant,g),now,read_only=True)
        assert state=='WAITING' and due==cutoff
    with NativeRecurring(w.databases.app_target,w.databases.migration_target) as pilot:
        assert pilot.admit(g) is None
        monkeypatch.setattr(ProviderChecks,'_now',staticmethod(lambda session:cutoff))
        job=pilot.admit(g);assert job
        # Direct claiming cannot bypass the cross-plan boundary either.
        monkeypatch.setattr(ProviderChecks,'_now',staticmethod(lambda session:cutoff-timedelta(microseconds=1)))
        assert w.jobs.claim_one_shot(job) is None
        monkeypatch.setattr(ProviderChecks,'_now',staticmethod(lambda session:cutoff))
        assert w.jobs.claim_one_shot(job) is not None


def test_native_cycles_use_existing_price_alerts_without_deliverable_notifications(native_pilot,usd_wire):
    from decimal import Decimal
    from backend.app.events.tracking_preferences import TrackingAlertPreferences
    from backend.app.providers import Price
    w=native_pilot;g=native_grant(w)
    TrackingAlertPreferences(w.auth).configure(w.watch.tokens[0],w.sub,w.stream,
        target=Price(Decimal('4300'),'INR',False),restock_enabled=True)
    RecurringConsent(w.auth).set(w.watch.tokens[0],w.sub,g,enabled=True,native=True)
    with NativeRecurring(w.databases.app_target,w.databases.migration_target) as pilot:
        assert run(w,pilot,g,usd_wire,amount=4400).status=='PERSISTED'
        for _ in range(3):age_synthetic_cycle(w)
        assert run(w,pilot,g,usd_wire,amount=4299).status=='PERSISTED'
    with w.databases.application.connect() as c:
        rows=c.execute(select(Decision.kind,Decision.origin,Decision.delivery_allowed).order_by(Decision.triggering_sequence)).all()
        assert rows==[('NO_ALERT','NATIVE_HTTPS',False),('TARGET_PRICE','NATIVE_HTTPS',False)]
        assert c.scalar(select(func.count()).select_from(db.NotificationOutbox))==0
        assert c.scalar(select(db.UserSubscription.status).where(db.UserSubscription.id==w.sub))=='PAUSED'
