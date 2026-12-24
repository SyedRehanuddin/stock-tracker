"""Actual PostgreSQL coordination, consent/unsubscribe races and commit ambiguity."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
import pytest
from sqlalchemy import event,update
from backend.app.database.models import User,UserSettings,NotificationOutbox,EmailTestAttempt
from backend.app.email_delivery.transport import LocalEmailSink
from backend.tests.integration.test_email_postgresql import email_graph,observations,watch,rows,restock,process
from backend.tests.integration.test_notification_races import observe_competing_statement

pytestmark=pytest.mark.db_integration


def mutate(w,a,change):
    if change=='unsubscribe':
        assert w.call('delete','/api/watchlist/'+a['subscription_id']).status_code==204;return
    with w.databases.application.begin() as c:
        if change=='consent':c.execute(update(User).where(User.id==w.users[0]).values(email_consented_at=None,email_authorization_id=None))
        elif change=='disable':c.execute(update(User).where(User.id==w.users[0]).values(status='DISABLED'))
        else:c.execute(UserSettings.__table__.insert().values(user_id=w.users[0],paused=True))


def test_competing_processors_record_one_durable_attempt_per_job(email_graph):
    w,a,b=email_graph;restock(w);sink=LocalEmailSink()
    with ThreadPoolExecutor(max_workers=3) as pool:
        results=list(pool.map(lambda _:process(w,sink),range(3)))
    assert sum(r.accepted for r in results)==2 and len(sink.messages)==2
    assert len(rows(w,EmailTestAttempt))==2


@pytest.mark.parametrize('change',['consent','disable','unsubscribe','pause'])
def test_processing_first_serializes_mutation_and_preserves_historical_test_evidence(email_graph,monkeypatch,change):
    from backend.app.notification_delivery import service
    w,a,b=email_graph;restock(w);sink=LocalEmailSink();selected=Event();release=Event();original=service.finalize
    # Acceptance persistence owns the short transaction; transport holds no locks.
    def paused(session,job,outcome,now):
        if job.recipient_id==w.users[0] and job.channel=='EMAIL':
            selected.set();assert release.wait(10)
        return original(session,job,outcome,now)
    monkeypatch.setattr(service,'finalize',paused)
    with ThreadPoolExecutor(max_workers=2) as pool:
        processing=pool.submit(process,w,sink)
        try:
            assert selected.wait(5)
            with observe_competing_statement(w) as waiting:
                changing=pool.submit(mutate,w,a,change);waiting()
        finally:release.set()
        assert processing.result(10).accepted==2;changing.result(10)
    assert process(w,sink).attempted==0
    assert len(rows(w,EmailTestAttempt))==2
    assert all(r.delivered_at is None for r in rows(w))


@pytest.mark.parametrize('change',['consent','disable'])
def test_mutation_first_waits_on_real_user_lock_then_suppresses_email(email_graph,change):
    w,a,b=email_graph;restock(w);sink=LocalEmailSink()
    with ThreadPoolExecutor(max_workers=1) as pool:
        with w.databases.application.begin() as c:
            values={'email_consented_at':None,'email_authorization_id':None} if change=='consent' else {'status':'DISABLED'}
            c.execute(update(User).where(User.id==w.users[0]).values(**values))
            with observe_competing_statement(w) as waiting:
                processing=pool.submit(process,w,sink);waiting()
        result=processing.result(10)
    assert result.suppressed==1 and result.accepted==1
    assert len(sink.messages)==1


def test_lost_commit_ack_is_reported_uncertain_and_durable_state_prevents_reprocessing(email_graph,monkeypatch):
    from backend.app.email_delivery import processor
    w,a,b=email_graph;restock(w);sink=LocalEmailSink();original=processor.build_engine
    def factory(*args,**kwargs):
        engine=original(*args,**kwargs)
        def lost_ack(connection):
            if connection.info.get('notification_delivery_phase')!='acknowledge':return
            # Test-only server commit followed by simulated lost client acknowledgment.
            connection.connection.driver_connection.commit()
            raise RuntimeError('FICTIONAL_LOST_COMMIT_ACK')
        event.listen(engine,'commit',lost_ack)
        return engine
    monkeypatch.setattr(processor,'build_engine',factory)
    with pytest.raises(processor.EmailProcessingError) as caught:process(w,sink)
    assert 'FICTIONAL_LOST' not in str(caught.value)
    monkeypatch.setattr(processor,'build_engine',original)
    assert len(rows(w,EmailTestAttempt))==1
    assert sum(r.state=='TEST_ACCEPTED' for r in rows(w) if r.channel=='EMAIL')==1
    from backend.tests.integration.test_notification_delivery_postgresql import engine_service,clock_after_work
    from datetime import timedelta
    now=clock_after_work(w)[0]+timedelta(seconds=31)
    assert engine_service(w,lambda:now).recover()['recovered']==1
    assert process(w,LocalEmailSink()).accepted==1
    assert len(rows(w,EmailTestAttempt))==2
    assert process(w,LocalEmailSink()).attempted==0


@pytest.mark.parametrize('change',['due','recipient'])
def test_candidate_lock_revalidates_due_time_and_original_locked_identity(email_graph,monkeypatch,change):
    from datetime import timedelta
    from sqlalchemy import delete,select
    from backend.app.email_delivery import processor
    w,a,b=email_graph;restock(w);sink=LocalEmailSink()
    job=next(r for r in rows(w) if r.channel=='EMAIL' and r.recipient_id==w.users[0])
    with w.databases.application.connect() as c:
        other=c.execute(select(User.__table__).where(User.id==w.users[1])).mappings().one()
    if change=='recipient':
        with w.databases.application.begin() as c:c.execute(delete(NotificationOutbox).where(
            NotificationOutbox.channel=='EMAIL',NotificationOutbox.recipient_id==w.users[1]))
    original=processor.build_engine
    def factory(*args,**kwargs):
        engine=original(*args,**kwargs);changed=False
        def maintenance(connection,cursor,statement,parameters,context,executemany):
            nonlocal changed
            if changed or 'FROM stocktracker.users' not in statement or 'FOR SHARE' not in statement:return
            changed=True
            # A trusted raw outbox maintenance write between selection and row lock.
            with w.databases.application.begin() as c:
                if change=='due':values={'available_at':job.created_at+timedelta(hours=1)}
                else:values={'recipient_id':w.users[1],'subscription_id':b['subscription_id'],
                    'source_subscription_id':b['subscription_id'],'email_authorization_id':other['email_authorization_id'],
                    'email_identity_digest':other['email_verified_digest'],'email_verified_at':other['email_verified_at'],
                    'email_consented_at':other['email_consented_at']}
                c.execute(update(NotificationOutbox).where(NotificationOutbox.id==job.id).values(**values))
        event.listen(engine,'before_cursor_execute',maintenance)
        return engine
    monkeypatch.setattr(processor,'build_engine',factory)
    result=process(w,sink)
    assert result.accepted==(1 if change=='due' else 0)
    changed=next(r for r in rows(w) if r.id==job.id)
    assert changed.state=='PENDING' and changed.attempt_count==0
