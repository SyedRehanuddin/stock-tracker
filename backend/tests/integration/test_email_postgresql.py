"""Trusted, fictional contact evidence exclusively in the guarded test database."""
from datetime import UTC,datetime,timedelta
from uuid import uuid4
import pytest
from sqlalchemy import delete,select,update,func
from sqlalchemy.orm import Session
from backend.app.database.models import User,UserSettings,NotificationOutbox,EmailTestAttempt
from backend.app.email_delivery.policy import contact_digest
from backend.tests.integration.test_observation_postgresql import observations,watch,run

pytestmark=pytest.mark.db_integration


@pytest.fixture
def email_graph(observations):
    w,a,b=observations
    with w.databases.application.begin() as c:
        now=c.scalar(select(func.clock_timestamp()))
        for user in w.users:
            email=f'fictional-{user.hex}@example.invalid'
            c.execute(update(User).where(User.id==user).values(email=email,email_verified_digest=contact_digest(email),
                email_verified_at=now-timedelta(hours=2),email_consented_at=now-timedelta(hours=1),email_authorization_id=uuid4()))
    try:yield w,a,b
    finally:
        with w.databases.application.begin() as c:
            ids=select(NotificationOutbox.id).where(NotificationOutbox.recipient_id.in_(w.users))
            from backend.app.database.models import NotificationDeliveryAttempt
            c.execute(delete(NotificationDeliveryAttempt).where(NotificationDeliveryAttempt.outbox_id.in_(ids)))
            c.execute(delete(EmailTestAttempt).where(EmailTestAttempt.outbox_id.in_(ids)))


def rows(w,model=NotificationOutbox):
    with Session(w.databases.application) as s:return s.scalars(select(model)).all()


def restock(w):
    for _ in range(3):run(w)


def test_fresh_restock_creates_independent_internal_and_email_snapshots(email_graph):
    w,a,b=email_graph;restock(w)
    saved=rows(w)
    assert len(saved)==4
    assert {(r.recipient_id,r.channel) for r in saved}=={(u,ch) for u in w.users for ch in ('INTERNAL','EMAIL')}
    assert len({r.event_id for r in saved})==1
    assert all(r.state=='PENDING' and r.delivered_at is None and r.attempt_count==0 for r in saved)
    assert all(r.email_authorization_id is not None for r in saved if r.channel=='EMAIL')
    assert all(r.email_authorization_id is None for r in saved if r.channel=='INTERNAL')


def process(w,sink,*,now=None):
    from backend.app.email_delivery.processor import LocalEmailProcessor
    return LocalEmailProcessor(w.databases.app_target,sink,clock=None if now is None else lambda:now).run()


def test_local_acceptance_records_test_evidence_and_never_delivered(email_graph):
    from backend.app.email_delivery.transport import LocalEmailSink
    w,a,b=email_graph;restock(w);sink=LocalEmailSink()
    result=process(w,sink)
    assert result.attempted==result.accepted==2
    assert len(sink.messages)==2 and len(rows(w,EmailTestAttempt))==2
    saved=rows(w)
    assert all(r.state=='TEST_ACCEPTED' and r.attempt_count==1 for r in saved if r.channel=='EMAIL')
    assert all(r.state=='PENDING' and r.attempt_count==0 for r in saved if r.channel=='INTERNAL')
    assert all(r.delivered_at is None and r.state!='DELIVERED' for r in saved)
    assert all(r.outcome=='TEST_ACCEPTED' and r.simulated for r in rows(w,EmailTestAttempt))
    assert process(w,sink).attempted==0 and len(sink.messages)==2


def test_retryable_failures_stop_at_three_utc_due_attempts(email_graph):
    from backend.app.email_delivery.transport import LocalEmailSink,TransportOutcome
    w,a,b=email_graph;restock(w)
    sink=LocalEmailSink((TransportOutcome.RETRYABLE_FAILURE,))
    now=max(r.created_at for r in rows(w))+timedelta(seconds=1)
    assert process(w,sink,now=now).retried==2
    assert process(w,sink,now=now+timedelta(seconds=29)).attempted==0
    assert process(w,sink,now=now+timedelta(seconds=30)).retried==2
    assert process(w,sink,now=now+timedelta(seconds=90)).failed==2
    assert process(w,sink,now=now+timedelta(hours=1)).attempted==0
    assert all(r.state=='FAILED' and r.attempt_count==3 and r.delivered_at is None for r in rows(w) if r.channel=='EMAIL')
    assert len(rows(w,EmailTestAttempt))==6


@pytest.mark.parametrize('change',['consent','disabled','email_changed','new_authorization','email_off','notifications_off','paused','subscription_paused','unsubscribe','stale'])
def test_current_permissions_suppress_pending_work_without_false_success(email_graph,change):
    from backend.app.database.models import UserSubscription
    from backend.app.email_delivery.transport import LocalEmailSink
    w,a,b=email_graph;restock(w)
    with w.databases.application.begin() as c:
        if change=='consent':c.execute(update(User).where(User.id==w.users[0]).values(email_consented_at=None,email_authorization_id=None))
        elif change=='disabled':c.execute(update(User).where(User.id==w.users[0]).values(status='DISABLED'))
        elif change=='email_changed':c.execute(update(User).where(User.id==w.users[0]).values(email='changed@example.invalid',email_verified_digest=None,email_verified_at=None,email_consented_at=None,email_authorization_id=None))
        elif change=='new_authorization':c.execute(update(User).where(User.id==w.users[0]).values(email_authorization_id=uuid4()))
        elif change in {'email_off','notifications_off','paused'}:
            c.execute(UserSettings.__table__.insert().values(user_id=w.users[0],**{
                'email_off':{'email_enabled':False},'notifications_off':{'notifications_enabled':False},'paused':{'paused':True}}[change]))
        elif change=='subscription_paused':c.execute(update(UserSubscription).where(UserSubscription.user_id==w.users[0]).values(status='PAUSED'))
    if change=='unsubscribe':assert w.call('delete','/api/watchlist/'+a['subscription_id']).status_code==204
    now=max(r.created_at for r in rows(w))+timedelta(seconds=1)
    if change=='stale':now+=timedelta(days=2)
    sink=LocalEmailSink();result=process(w,sink,now=now)
    own=next(r for r in rows(w) if r.recipient_id==w.users[0] and r.channel=='EMAIL')
    assert own.state=='CANCELED' and own.attempt_count==0 and own.delivered_at is None
    assert len(sink.messages)==(0 if change=='stale' else 1)


def test_unsubscribe_after_sink_acceptance_detaches_but_preserves_attempt_history(email_graph):
    from backend.app.email_delivery.transport import LocalEmailSink
    w,a,b=email_graph;restock(w);process(w,LocalEmailSink())
    assert w.call('delete','/api/watchlist/'+a['subscription_id']).status_code==204
    own=[r for r in rows(w) if r.recipient_id==w.users[0]]
    assert all(r.subscription_id is None for r in own)
    assert {r.channel:r.state for r in own}=={'EMAIL':'TEST_ACCEPTED','INTERNAL':'CANCELED'}
    assert len(rows(w,EmailTestAttempt))==2
    assert w.add(product='SIM-ORBIT-MOUSE').status_code==201
    run(w);assert len(rows(w))==4


def test_attempt_failure_rolls_back_database_work_and_sanitizes_errors(email_graph,monkeypatch):
    from backend.app.email_delivery import processor
    from backend.app.email_delivery.transport import LocalEmailSink
    w,a,b=email_graph;restock(w);sink=LocalEmailSink();original=processor.record_attempt
    def failed(*args,**kwargs):raise RuntimeError('FICTIONAL_PRIVATE_EMAIL_URL_PASSWORD')
    monkeypatch.setattr(processor,'record_attempt',failed)
    with pytest.raises(processor.EmailProcessingError) as caught:process(w,sink)
    assert 'FICTIONAL_PRIVATE' not in str(caught.value)
    assert not rows(w,EmailTestAttempt)
    from backend.app.database.models import NotificationDeliveryAttempt
    assert not rows(w,NotificationDeliveryAttempt)
    assert sum(r.dispatch_started_at is not None and r.attempt_count==1 for r in rows(w))==1
    monkeypatch.setattr(processor,'record_attempt',original)
    from backend.tests.integration.test_notification_delivery_postgresql import engine_service,clock_after_work
    now=clock_after_work(w)[0]+timedelta(seconds=31)
    assert engine_service(w,lambda:now).recover()=={'recovered':1,'ambiguous':1,'canceled':0}
    assert process(w,sink).accepted==1 and len(sink.messages)==2
    assert {r.outcome for r in rows(w,EmailTestAttempt)}=={'TEST_AMBIGUOUS','TEST_ACCEPTED'}


@pytest.mark.parametrize('missing',['verification','consent','email_preference'])
def test_email_selection_needs_event_time_evidence_and_never_backfills(email_graph,missing):
    from backend.app.events.storage import record_restock
    from backend.app.database.models import StockCheckAttempt
    w,a,b=email_graph
    with w.databases.application.begin() as c:
        user=c.execute(select(User.__table__).where(User.id==w.users[0])).mappings().one()
        evidence={k:user[k] for k in ('email_verified_at','email_verified_digest','email_consented_at','email_authorization_id')}
        if missing=='verification':c.execute(update(User).where(User.id==w.users[0]).values(**{k:None for k in evidence}))
        elif missing=='consent':c.execute(update(User).where(User.id==w.users[0]).values(email_consented_at=None,email_authorization_id=None))
        else:c.execute(UserSettings.__table__.insert().values(user_id=w.users[0],email_enabled=False))
    restock(w)
    assert len(rows(w))==3 and {r.recipient_id for r in rows(w) if r.channel=='EMAIL'}=={w.users[1]}
    with w.databases.application.begin() as c:
        if missing=='email_preference':c.execute(update(UserSettings).where(UserSettings.user_id==w.users[0]).values(email_enabled=True))
        else:c.execute(update(User).where(User.id==w.users[0]).values(**evidence))
    with Session(w.databases.application) as s:
        attempts=s.scalars(select(StockCheckAttempt).order_by(StockCheckAttempt.mock_sequence)).all()
        assert record_restock(s,attempts[1],attempts[2]) is None;s.commit()
    run(w);assert len(rows(w))==3


def test_default_unverified_accounts_and_public_verification_forgery_stay_blocked(watch):
    with watch.databases.application.connect() as c:
        assert all(row==(None,None,None,None) for row in c.execute(select(User.email_verified_at,
            User.email_verified_digest,User.email_consented_at,User.email_authorization_id).where(User.id.in_(watch.users))))
    for field,value in [('email_verified_at','2030-01-01T00:00:00Z'),('email_authorization_id',str(uuid4())),
        ('verified',True),('email_consented_at','2030-01-01T00:00:00Z')]:
        response=watch.call('post','/api/auth/register',json={'email':'fictional-forgery@example.com',
            'password':'Fictional only password 42!',field:value})
        assert response.status_code==422 and response.json()=={'detail':'Invalid request.'}
    assert all(r.email_verified_at is None for r in rows(watch,User))


def test_database_rejects_contact_change_without_clearing_verification_and_email_duplicates(email_graph):
    from sqlalchemy.exc import IntegrityError
    w,a,b=email_graph;restock(w)
    with Session(w.databases.application) as s:
        with pytest.raises(IntegrityError) as caught:
            s.execute(update(User).where(User.id==w.users[0]).values(email='different@example.invalid'))
        assert caught.value.orig.sqlstate=='23514';s.rollback()
        job=next(r for r in rows(w) if r.channel=='EMAIL')
        data={col.name:getattr(job,col.name) for col in NotificationOutbox.__table__.c}
        data.update(id=uuid4(),event_key='FICTIONAL_DUPLICATE_EMAIL')
        with pytest.raises(IntegrityError) as caught:s.execute(NotificationOutbox.__table__.insert().values(**data))
        assert caught.value.orig.sqlstate=='23505';s.rollback()


@pytest.mark.parametrize('outcome',['PERMANENT_FAILURE','AMBIGUOUS'])
def test_permanent_and_ambiguous_sink_results_are_terminal_test_failures(email_graph,outcome):
    from backend.app.email_delivery.transport import LocalEmailSink,TransportOutcome
    w,a,b=email_graph;restock(w)
    sink=LocalEmailSink((TransportOutcome(outcome),))
    assert process(w,sink).failed==2 and process(w,sink).attempted==0
    assert all(r.outcome=='TEST_'+outcome for r in rows(w,EmailTestAttempt))
    assert all(r.delivered_at is None for r in rows(w))


def test_transport_exception_is_sanitized_terminal_ambiguity(email_graph,monkeypatch,caplog):
    from backend.app.email_delivery.transport import LocalEmailSink
    w,a,b=email_graph;restock(w);sink=LocalEmailSink()
    def failed(*args,**kwargs):raise RuntimeError('fictional-private-address@example.invalid FICTIONAL_PRIVATE')
    monkeypatch.setattr(sink,'submit',failed)
    assert process(w,sink).failed==2 and process(w,sink).attempted==0
    assert all(r.outcome=='TEST_AMBIGUOUS' for r in rows(w,EmailTestAttempt))
    assert not caplog.records


def test_scheduled_event_captures_email_and_internal_work_atomically(email_graph):
    from backend.app.database.models import UserSubscription
    from backend.app.scheduler.service import Scheduler
    w,a,b=email_graph;run(w);run(w)
    with w.databases.application.begin() as c:c.execute(update(UserSubscription).where(
        UserSubscription.user_id.in_(w.users)).values(next_check_at=datetime(2020,1,1,tzinfo=UTC)))
    result=Scheduler(w.databases.app_target).cycle()
    assert result.persisted_checks==1 and len(rows(w))==4


def test_email_insert_failure_rolls_back_observation_event_and_internal_snapshot(email_graph,monkeypatch):
    from backend.app.notifications import storage
    from backend.app.observations.execution import CheckExecutionError
    from backend.app.database.models import StockCheckAttempt,StockEvent
    w,a,b=email_graph;run(w);run(w)
    def failed(*args,**kwargs):raise RuntimeError('FICTIONAL_EMAIL_INSERT_FAILURE')
    monkeypatch.setattr(storage,'insert_email_recipient',failed)
    with pytest.raises(CheckExecutionError):run(w)
    assert len(rows(w,StockCheckAttempt))==2 and not rows(w,StockEvent) and not rows(w)


def test_email_work_is_not_leaked_in_owner_only_internal_api_even_for_admin(email_graph):
    w,a,b=email_graph;restock(w)
    with w.databases.application.begin() as c:c.execute(update(User).where(User.id==w.users[0]).values(role='ADMIN'))
    first=w.call('get','/api/notifications',params={'user_id':str(w.users[1])})
    second=w.call('get','/api/notifications',who=1)
    assert len(first.json()['items'])==len(second.json()['items'])==1
    assert first.json()['items'][0]['channel']=='INTERNAL'
    assert first.json()['items'][0]['id']!=second.json()['items'][0]['id']
    assert not any(term in first.text for term in ('@','email_identity_digest','authorization_id'))
