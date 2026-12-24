"""Entire fixture-to-decision-to-outbox-to-fake-delivery path, guarded test DB only."""
from datetime import timedelta
from uuid import uuid4
import pytest
from sqlalchemy import select,func,delete,update
from backend.app.database import models as db
from backend.app.events.tracking_models import TrackingAlertDecision as Decision
from backend.app.email_delivery.policy import contact_digest
from backend.tests.integration.test_controlled_recurring_postgresql import recurring,shot,amazon,watch,quota,grant,run,age_synthetic_cycle
from backend.tests.integration.test_clair_usd_postgresql import usd_wire
from backend.tests.integration.test_recurring_checks_postgresql import local_database_only

pytestmark=pytest.mark.db_integration


@pytest.fixture
def delivery(recurring):
    w=recurring
    try:
        with w.databases.application.begin() as c:
            now=c.scalar(select(func.clock_timestamp()));email=f'fictional-{w.watch.users[0].hex}@example.invalid'
            c.execute(update(db.User).where(db.User.id==w.watch.users[0]).values(email=email,email_verified_digest=contact_digest(email),
                email_verified_at=now-timedelta(hours=2),email_consented_at=now-timedelta(hours=1),email_authorization_id=uuid4()))
        from backend.tests.integration.test_telegram_postgresql import link,consent
        link(w.watch);consent(w.watch)
        from backend.app.notification_delivery.private_delivery import DeliveryPreferences
        with w.databases.application.begin() as c:
            from sqlalchemy.dialects.postgresql import insert
            c.execute(insert(db.UserSettings).values(user_id=w.watch.users[0],email_enabled=True,telegram_enabled=True)
                .on_conflict_do_update(index_elements=['user_id'],set_={'email_enabled':True,'telegram_enabled':True}))
        DeliveryPreferences(w.auth).set(w.watch.tokens[0],email_enabled=True,telegram_enabled=True)
        yield w
    finally:
        with w.databases.application.begin() as c:
            ids=select(db.NotificationOutbox.id).where(db.NotificationOutbox.recipient_id.in_(w.watch.users))
            c.execute(delete(db.NotificationDeliveryAttempt).where(db.NotificationDeliveryAttempt.outbox_id.in_(ids)))
            c.execute(delete(db.EmailTestAttempt).where(db.EmailTestAttempt.outbox_id.in_(ids)))
            c.execute(delete(db.NotificationOutbox).where(db.NotificationOutbox.recipient_id.in_(w.watch.users)))
            c.execute(delete(db.TelegramBinding).where(db.TelegramBinding.user_id.in_(w.watch.users)))
            c.execute(delete(db.TelegramLinkChallenge).where(db.TelegramLinkChallenge.user_id.in_(w.watch.users)))


def crossing(w,wire,*,restock=False,unknown=False):
    from decimal import Decimal
    from backend.app.providers import Price
    from backend.app.events.tracking_preferences import TrackingAlertPreferences
    from backend.app.real_checks.controlled_recurring import RecurringConsent,OfflineRecurring
    TrackingAlertPreferences(w.auth).configure(w.watch.tokens[0],w.sub,w.stream,target=Price(Decimal('4300'),'INR',False),restock_enabled=True)
    g=grant(w);RecurringConsent(w.auth).set(w.watch.tokens[0],w.sub,g,enabled=True)
    with OfflineRecurring(w.databases.app_target,w.databases.migration_target) as coordinator:
        assert run(w,coordinator,g,wire,state='UNKNOWN' if unknown else 'UNAVAILABLE' if restock else 'AVAILABLE',amount=4400).status=='PERSISTED'
        if unknown:return
        age_synthetic_cycle(w)
        assert run(w,coordinator,g,wire,amount=4299).status=='PERSISTED'


@pytest.mark.parametrize('restock',[False,True])
def test_crossing_queues_once_and_both_fake_channels_accept_without_sending(delivery,usd_wire,restock):
    from backend.app.notification_delivery.service import LeaseService
    from backend.app.notification_delivery.runner import run as deliver
    from backend.app.notification_delivery.offline_adapters import FakeReply,FakeSMTP,FakeBotAPI,OfflineSMTP,OfflineTelegram
    w=delivery;crossing(w,usd_wire,restock=restock)
    with w.databases.application.connect() as c:
        rows=c.execute(select(db.NotificationOutbox.__table__)).mappings().all()
        assert len(rows)==2 and {r['channel'] for r in rows}=={'EMAIL','TELEGRAM'}
        assert all(r['notification_type']==('RESTOCK' if restock else 'TARGET_PRICE') and r['event_id'] is None and r['tracking_origin']=='OFFLINE_FIXTURE' for r in rows)
    smtp=FakeSMTP([FakeReply(250)]);bot=FakeBotAPI([FakeReply(200,True)])
    service=LeaseService(w.databases.app_target)
    for channel,sink in [('EMAIL',OfflineSMTP(smtp)),('TELEGRAM',OfflineTelegram(bot))]:
        result=deliver(service,channel,sink,20);assert result['accepted']==1 and result['externally_delivered']==0
        assert deliver(service,channel,sink,20)['attempted']==0
    assert smtp.calls==bot.calls==1
    with w.databases.application.connect() as c:
        assert c.scalar(select(func.count()).select_from(db.NotificationDeliveryAttempt))==2
        assert all(r.state=='TEST_ACCEPTED' and r.delivered_at is None for r in c.execute(select(db.NotificationOutbox.__table__)).all())


def test_unknown_never_becomes_work(delivery,usd_wire):
    w=delivery;crossing(w,usd_wire,unknown=True)
    with w.databases.application.connect() as c:assert c.scalar(select(func.count()).select_from(db.NotificationOutbox))==0


def test_preference_changes_cancel_pending_and_do_not_backfill(delivery,usd_wire):
    from backend.app.notification_delivery.private_delivery import DeliveryPreferences
    from backend.app.notification_delivery.service import LeaseService
    w=delivery;crossing(w,usd_wire);prefs=DeliveryPreferences(w.auth)
    before=prefs.read(w.watch.tokens[0]);assert len(before['items'])==2
    assert all(c['reason']=='TEST_READY' for c in before['channels'].values())
    revision=before['preferences']['revision']
    assert prefs.set(w.watch.tokens[0],email_enabled=True,telegram_enabled=True)['preferences']['revision']==revision
    result=prefs.set(w.watch.tokens[0],email_enabled=False,telegram_enabled=False)
    assert result['preferences']['revision']!=revision
    prefs.set(w.watch.tokens[0],email_enabled=True,telegram_enabled=True)
    assert all(x['state']=='CANCELED' for x in prefs.read(w.watch.tokens[0])['items'])
    assert LeaseService(w.databases.app_target).claim('EMAIL')==[]
    assert prefs.read(w.watch.tokens[1])['items']==[]


@pytest.mark.parametrize('started',[False,True])
def test_expiry_fences_stale_workers_and_never_retries_ambiguity(delivery,usd_wire,started):
    from backend.app.notification_delivery.service import LeaseService
    from backend.app.notification_delivery.contracts import Outcome
    w=delivery;crossing(w,usd_wire)
    with w.databases.application.connect() as c:clock=[c.scalar(select(func.clock_timestamp()))]
    s=LeaseService(w.databases.app_target,clock=lambda:clock[0],lease_seconds=5)
    old=s.claim('EMAIL')[0]
    if started:assert s.begin(old) is not None
    clock[0]+=timedelta(seconds=5);result=s.recover(channel='EMAIL')
    if started:
        assert result['ambiguous']==1 and s.claim('EMAIL')==[]
        assert s.acknowledge(old,Outcome.ACCEPTED)['status']=='STALE'
    else:
        assert result['recovered']==1
        new=s.claim('EMAIL')[0];assert new.generation==old.generation+1
        assert s.begin(old) is None and s.begin(new) is not None


@pytest.mark.parametrize('channel,status,ok,state,reason',[
    ('EMAIL',550,None,'FAILED','PERMANENT_FAILURE'),('EMAIL',None,None,'FAILED','AMBIGUOUS'),
    ('EMAIL',421,None,'RETRY',None),('TELEGRAM',403,False,'FAILED','PERMANENT_FAILURE'),
    ('TELEGRAM',504,None,'FAILED','AMBIGUOUS')])
def test_injected_rejection_timeout_and_bounded_retries(delivery,usd_wire,channel,status,ok,state,reason):
    from backend.app.notification_delivery.service import LeaseService
    from backend.app.notification_delivery.runner import run as deliver
    from backend.app.notification_delivery.offline_adapters import FakeReply,FakeSMTP,FakeBotAPI,OfflineSMTP,OfflineTelegram
    w=delivery;crossing(w,usd_wire)
    with w.databases.application.connect() as c:clock=[c.scalar(select(func.clock_timestamp()))]
    s=LeaseService(w.databases.app_target,clock=lambda:clock[0])
    fake=(FakeSMTP if channel=='EMAIL' else FakeBotAPI)([FakeReply(status,ok)])
    adapter=(OfflineSMTP if channel=='EMAIL' else OfflineTelegram)(fake)
    assert deliver(s,channel,adapter,20)['attempted']==1
    with w.databases.application.connect() as c:
        row=c.execute(select(db.NotificationOutbox.__table__).where(db.NotificationOutbox.channel==channel)).one()
        assert (row.state,row.terminal_reason,row.delivered_at)==(state,reason,None)
    if state=='RETRY':
        clock[0]+=timedelta(seconds=31);assert deliver(s,channel,adapter,20)['retried']==1
        clock[0]+=timedelta(seconds=61);assert deliver(s,channel,adapter,20)['failed']==1
        clock[0]+=timedelta(seconds=120)
    assert deliver(s,channel,adapter,20)['attempted']==0
    assert fake.calls==(3 if state=='RETRY' else 1)


def test_concurrent_claims_and_mixed_message_families_do_not_consume_wrong_work(delivery,usd_wire):
    from concurrent.futures import ThreadPoolExecutor
    from backend.app.notification_delivery.service import LeaseService
    from backend.app.notification_delivery.runner import run as deliver
    from backend.app.notification_delivery.ops import inspect_work
    from backend.app.email_delivery.transport import LocalEmailSink
    w=delivery;crossing(w,usd_wire)
    assert deliver(LeaseService(w.databases.app_target),'EMAIL',LocalEmailSink(),20)['attempted']==0
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(lambda _:LeaseService(w.databases.app_target).claim('EMAIL'),range(2)))
    assert sorted(map(len,results))==[0,1]
    assert inspect_work(LeaseService(w.databases.app_target))['counts']['total']==2


def test_owner_api_csrf_strict_body_default_gates_and_cancellation(delivery,usd_wire):
    from backend.tests.integration.test_private_alerts_postgresql import private_client,put
    from backend.app.browser.security import SESSION_COOKIE
    from backend.app.main import create_app
    w=delivery;crossing(w,usd_wire)
    assert not any('/api/notification-private' in path for path in create_app().openapi()['paths'])
    with private_client(w) as c:
        c.cookies.set(SESSION_COOKIE,w.watch.tokens[0])
        r=c.get('/api/notification-private');assert r.status_code==200
        body=r.json();assert len(body['items'])==2 and body['external_delivery_enabled'] is False
        assert not any(x in r.text for x in ('TEST_CHAT_','TEST_USER_', 'example.invalid','digest','authorization_id'))
        assert c.put('/api/notification-private/preferences',json={'email_enabled':False,'telegram_enabled':False}).status_code==403
        assert put(c,'/api/notification-private/preferences',{'email_enabled':'true','telegram_enabled':False}).status_code==422
        job=body['items'][0]['id']
        c.cookies.set(SESSION_COOKIE,w.watch.tokens[1])
        csrf=c.get('/api/browser/auth/csrf',headers={'X-StockTracker-CSRF':'bootstrap','Origin':'https://localhost:8445'}).json()['csrf_token']
        assert c.post(f'/api/notification-private/{job}/cancel',headers={'Origin':'https://localhost:8445','X-CSRF-Token':csrf},json={'cancel':True}).status_code==404
        c.cookies.set(SESSION_COOKIE,w.watch.tokens[0])
        csrf=c.get('/api/browser/auth/csrf',headers={'X-StockTracker-CSRF':'bootstrap','Origin':'https://localhost:8445'}).json()['csrf_token']
        response=c.post(f'/api/notification-private/{job}/cancel',headers={'Origin':'https://localhost:8445','X-CSRF-Token':csrf},json={'cancel':True})
        assert response.status_code==200 and response.json()['state']=='CANCELED'


def test_null_or_native_provenance_cannot_evade_outbox_database_constraints(delivery,usd_wire):
    from sqlalchemy.exc import IntegrityError
    w=delivery;crossing(w,usd_wire)
    for origin in (None,'NATIVE_HTTPS'):
        with pytest.raises(IntegrityError):
            with w.databases.application.begin() as c:c.execute(update(db.NotificationOutbox).where(db.NotificationOutbox.tracking_decision_id.is_not(None)).values(tracking_origin=origin))


def test_observation_transaction_rollback_cannot_leave_outbox_work(delivery,usd_wire,monkeypatch):
    from backend.app.notification_delivery import tracking_work
    original=tracking_work.enqueue
    def fail(session,decision_id,now):
        original(session,decision_id,now)
        if session.get(Decision,decision_id).kind in {'TARGET_PRICE','RESTOCK'}:
            raise ValueError('Synthetic atomic-completion failure')
    monkeypatch.setattr(tracking_work,'enqueue',fail)
    with pytest.raises(ValueError,match='Synthetic atomic-completion failure'):crossing(delivery,usd_wire)
    with delivery.databases.application.connect() as c:
        assert c.scalar(select(func.count()).select_from(db.NotificationOutbox))==0
        assert not c.scalar(select(Decision.id).where(Decision.kind.in_(['TARGET_PRICE','RESTOCK'])))
