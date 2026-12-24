"""Owner-facing readiness/frequency only; guarded test database, no live work."""
from sqlalchemy import select,func
import pytest
from backend.app.browser.security import SESSION_COOKIE
from backend.app.database import models as db
from backend.app.quotas.models import ProviderQuotaReservation as Debit
from backend.app.watchlist.service import WatchlistService
from backend.app.watchlist.config import WatchlistSettings
from backend.app.real_checks.asa_routes import ASAEntry
from backend.tests.integration.test_private_alerts_postgresql import (
    private_client,put,native,shot,amazon,watch,quota,usd_wire,local_database_only,
)

pytestmark=pytest.mark.db_integration
def path(w):return f'/api/monitoring-private/subscriptions/{w.sub}'

def test_readiness_has_a_real_last_success_but_never_grants_execution(native):
    w=native;w.run_native_fixture(4299)
    with private_client(w) as c:
        c.cookies.set(SESSION_COOKIE,w.watch.tokens[0]);r=c.get(path(w));assert r.status_code==200
        data=r.json();assert data['provider']=='clair' and data['pin']=='700001'
        assert data['subscription_status']=='PAUSED' and data['execution_enabled'] is False
        assert data['next_eligible_at'] is None and data['last_successful_at'] is not None
        assert 'RECURRING_DISABLED' in data['reasons'] and 'MONITORING_PAUSED' in data['reasons']
        assert data['external_delivery_enabled'] is False
        c.cookies.set(SESSION_COOKIE,w.watch.tokens[1]);assert c.get(path(w)).status_code==404
    with w.databases.application.connect() as c:
        assert c.scalar(select(func.count()).select_from(db.NotificationOutbox))==0

def test_frequency_updates_only_paused_clair_and_does_not_reschedule_or_resume(native):
    w=native
    with private_client(w) as c:
        c.cookies.set(SESSION_COOKIE,w.watch.tokens[0]);before=c.get(path(w)).json()
        r=put(c,path(w)+'/interval',{'interval_seconds':1800});assert r.status_code==200
        assert r.json()['interval_seconds']==1800 and r.json()['status']=='PAUSED'
        after=c.get(path(w)).json();assert after['saved_due_at']==before['saved_due_at']
        assert put(c,path(w)+'/interval',{'interval_seconds':1800,'paused':False}).status_code==422
        assert c.put(path(w)+'/interval',json={'interval_seconds':900}).status_code==403
        assert w.watch.call('patch',f'/api/watchlist/{w.sub}/tracking',json={'paused':False}).status_code==409
        c.cookies.set(SESSION_COOKIE,w.watch.tokens[1]);assert put(c,path(w)+'/interval',{'interval_seconds':900}).status_code==404
    with w.databases.application.connect() as c:
        assert c.scalar(select(db.UserSubscription.status).where(db.UserSubscription.id==w.sub))=='PAUSED'

def test_unknown_attempt_retains_last_success_and_billing_is_not_reconciled(native,usd_wire):
    w=native;w.run_native_fixture(4299)
    with private_client(w) as c:
        c.cookies.set(SESSION_COOKIE,w.watch.tokens[0]);successful=c.get(path(w)).json()['last_successful_at']
        usd_wire[1]=('X-Request-Cost-USD','invalid')
        w.run_native_fixture(state='UNKNOWN')
        with w.databases.application.connect() as conn:
            last=conn.scalar(select(Debit.id).order_by(Debit.created_at.desc()).limit(1))
        result=c.get(path(w));assert result.status_code==200
        data=result.json();assert data['last_successful_at']==successful
        assert data['provider_error'] is True and data['budget_status']=='BLOCKED'
        assert 'BILLING_UNCERTAIN' in data['reasons'] and data['next_eligible_at'] is None
        assert result.json()['execution_enabled'] is False
    with w.databases.application.connect() as c:assert c.scalar(select(Debit.state).where(Debit.id==last))=='UNCERTAIN'

def test_asa_is_blocked_even_when_owned_and_interval_cannot_activate_it(native):
    w=native;entry=WatchlistService(w.auth,WatchlistSettings).add_asa(w.watch.tokens[0],ASAEntry(input='B0GQTSHLLR',country='in'))
    url=f'/api/monitoring-private/subscriptions/{entry.subscription_id}'
    with private_client(w) as c:
        c.cookies.set(SESSION_COOKIE,w.watch.tokens[0]);r=c.get(url);assert r.status_code==200
        data=r.json();assert data['provider']=='amazon-scraper-api' and data['pin'] is None
        assert 'ASA_LIVE_BLOCKED' in data['reasons'] and data['execution_enabled'] is False
        assert put(c,url+'/interval',{'interval_seconds':900}).status_code==409

@pytest.mark.parametrize('value',[0,59,True,'900',2147483648])
def test_private_interval_validation_does_not_coerce_or_bypass(native,value):
    with private_client(native) as c:
        c.cookies.set(SESSION_COOKIE,native.watch.tokens[0])
        assert put(c,path(native)+'/interval',{'interval_seconds':value}).status_code==422

def test_owner_settings_are_preferences_not_real_tracking_authority(native):
    w=native
    with private_client(w) as c:
        c.cookies.set(SESSION_COOKIE,w.watch.tokens[0])
        for paused in (True,False):
            proof=c.get('/api/browser/auth/csrf',headers={'X-StockTracker-CSRF':'bootstrap','Origin':'https://localhost:8445'}).json()
            r=c.patch('/api/settings',json={'paused':paused,'email_enabled':False,'telegram_enabled':False},headers={'Origin':'https://localhost:8445','X-CSRF-Token':proof['csrf_token']});assert r.status_code==200
            ready=c.get(path(w)).json();assert ready['account_requests_allowed'] is not paused
            assert ready['subscription_status']=='PAUSED' and ready['execution_enabled'] is False
        c.cookies.set(SESSION_COOKIE,w.watch.tokens[1]);assert c.get('/api/settings').json()['paused'] is False

def test_simulation_is_authenticated_and_creates_no_records(native):
    w=native
    with private_client(w) as c:
        assert c.get('/api/monitoring-private/simulation').status_code==401
        c.cookies.set(SESSION_COOKIE,w.watch.tokens[0])
        for scenario in ('READY','PAUSED','BUDGET_EMPTY','UNCERTAIN_BILLING','EXPIRED_APPROVAL','CONCURRENT_CLAIM','EMERGENCY_STOP'):
            r=c.get('/api/monitoring-private/simulation?scenario='+scenario);assert r.status_code==200
            assert r.json()['synthetic'] is True and r.json()['dispatch_allowed'] is False
        assert c.get('/api/monitoring-private/simulation?scenario=READY&execute=true').status_code==422
        assert c.get(path(w)+'?enable=true').status_code==422
    with w.databases.application.connect() as c:
        assert c.scalar(select(func.count()).select_from(db.StockCheckAttempt))==0
        assert c.scalar(select(func.count()).select_from(Debit))==0
        assert c.scalar(select(func.count()).select_from(db.NotificationOutbox))==0


def test_concurrent_frequency_updates_are_serialized_without_rescheduling(native):
    from concurrent.futures import ThreadPoolExecutor
    from backend.app.real_checks.monitoring_readiness import MonitoringReadiness,IntervalInput
    w=native;service=MonitoringReadiness(w.auth)
    before=service.read(w.watch.tokens[0],w.sub)
    def save(seconds):return service.interval(w.watch.tokens[0],w.sub,IntervalInput(interval_seconds=seconds))
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(save,[1800,3600]))
    assert {r.interval_seconds for r in results}=={1800,3600}
    after=service.read(w.watch.tokens[0],w.sub)
    assert after.interval_seconds in (1800,3600)
    assert after.saved_due_at==before.saved_due_at and after.subscription_status=='PAUSED'
    with w.databases.application.connect() as c:
        assert c.scalar(select(func.count()).select_from(Debit))==0
        assert c.scalar(select(func.count()).select_from(db.StockCheckAttempt))==0


def test_frequency_body_and_private_origin_fail_closed(native):
    w=native
    with private_client(w) as c:
        c.cookies.set(SESSION_COOKIE,w.watch.tokens[0])
        proof=c.get('/api/browser/auth/csrf',headers={'X-StockTracker-CSRF':'bootstrap','Origin':'https://localhost:8445'}).json()['csrf_token']
        headers={'Origin':'https://localhost:8445','Content-Type':'application/json','X-CSRF-Token':proof}
        assert c.put(path(w)+'/interval',content='{"interval_seconds":900,"interval_seconds":1800}',headers=headers).status_code==422
        assert c.put(path(w)+'/interval',content=' '*1025,headers=headers).status_code==413
        assert c.put(path(w)+'/interval',json={'interval_seconds':900},headers={**headers,'Origin':'https://example.invalid'}).status_code==403
        assert c.get(path(w),headers={'Host':'example.invalid'}).status_code in (400,403,404)
        assert put(c,path(w)+'/interval?execute=true',{'interval_seconds':900}).status_code==422
