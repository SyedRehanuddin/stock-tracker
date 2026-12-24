"""Real claim contention and revocation that completes while local transport is blocked."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
import pytest
from sqlalchemy import select,update,event
from sqlalchemy.orm import Session
from backend.app.database.models import User,NotificationOutbox,NotificationDeliveryAttempt
from backend.app.notification_delivery.service import LeaseService
from backend.app.notification_delivery.contracts import DeliveryFailure
from backend.tests.integration.test_telegram_postgresql import telegram_graph,email_graph,observations,watch,restock,rows,tg_process,consent,link
from backend.tests.integration.test_email_postgresql import process
from backend.tests.integration.test_settings_notifications import ready
from backend.tests.integration.test_settings_postgresql import settings
from backend.tests.integration.test_notification_delivery_postgresql import engine_service
from backend.tests.integration.test_notification_races import observe_competing_statement

pytestmark=pytest.mark.db_integration


def test_competing_claimers_own_distinct_jobs_and_do_not_duplicate_a_live_claim(email_graph):
    w,a,b=email_graph;restock(w)
    with ThreadPoolExecutor(max_workers=6) as pool:
        batches=list(pool.map(lambda _:engine_service(w).claim('EMAIL',limit=1),range(6)))
    tickets=[t for batch in batches for t in batch]
    assert len(tickets)==2 and len({t.job_id for t in tickets})==2 and len({t.token for t in tickets})==2
    assert not rows(w,NotificationDeliveryAttempt)


def test_competing_begins_wait_on_real_lock_and_only_one_can_start(email_graph,monkeypatch):
    w,a,b=email_graph;restock(w);service=engine_service(w);ticket=service.claim('EMAIL',limit=1)[0]
    reached=Event();release=Event();original=LeaseService.locked_jobs
    def held(session,snapshots):
        jobs=original(session,snapshots)
        if session.connection().info['notification_delivery_phase']=='begin':
            reached.set();assert release.wait(10)
        return jobs
    monkeypatch.setattr(LeaseService,'locked_jobs',staticmethod(held))
    with ThreadPoolExecutor(max_workers=2) as pool:
        first=pool.submit(service.begin,ticket)
        try:
            assert reached.wait(5)
            with observe_competing_statement(w) as waiting:
                second=pool.submit(engine_service(w).begin,ticket);waiting()
        finally:release.set()
        results=[first.result(10),second.result(10)]
    assert sum(value is not None for value in results)==1
    assert next(r for r in rows(w) if r.id==ticket.job_id).attempt_count==1


@pytest.mark.parametrize('claim_first',[False,True])
@pytest.mark.parametrize('change',['preference','unsubscribe'])
def test_claim_and_current_mutations_serialize_on_observed_postgresql_contention(email_graph,monkeypatch,claim_first,change):
    from backend.app.settings import service as settings_service
    w,a,b=email_graph;restock(w);reached=Event();release=Event()
    if claim_first:
        original=LeaseService.locked_jobs
        def held(session,snapshots):
            result=original(session,snapshots);reached.set();assert release.wait(10);return result
        monkeypatch.setattr(LeaseService,'locked_jobs',staticmethod(held))
    else:
        if change=='preference':module,name=settings_service,'effective_settings'
        else:
            from backend.app.watchlist import service as watchlist_service
            module,name=watchlist_service,'cancel_subscription'
        original=getattr(module,name)
        def held(*args,**kwargs):reached.set();assert release.wait(10);return original(*args,**kwargs)
        monkeypatch.setattr(module,name,held)
    claim=lambda:engine_service(w).claim('EMAIL',limit=20)
    def patch():
        if change=='preference':return settings(w,email_enabled=False)
        response=w.call('delete','/api/watchlist/'+a['subscription_id']);assert response.status_code==204
        return response
    with ThreadPoolExecutor(max_workers=2) as pool:
        first=pool.submit(claim if claim_first else patch)
        try:
            assert reached.wait(5)
            with observe_competing_statement(w) as waiting:
                second=pool.submit(patch if claim_first else claim);waiting()
        finally:release.set()
        one=first.result(10);two=second.result(10)
    tickets=one if claim_first else two
    assert len(tickets)==(2 if claim_first else 1)
    own=next(r for r in rows(w) if r.channel=='EMAIL' and r.recipient_id==w.users[0])
    if claim_first:
        assert engine_service(w).begin(next(t for t in tickets if t.job_id==own.id)) is None
    assert next(r for r in rows(w) if r.id==own.id).state=='CANCELED'


@pytest.mark.parametrize('channel,change',[(channel,change) for channel in ('EMAIL','TELEGRAM')
    for change in ('global_pause','preference','consent','unsubscribe','disable')]+[('TELEGRAM','revoke')])
def test_current_revocation_can_commit_during_sink_and_late_ack_cannot_restore_authorization(telegram_graph,monkeypatch,channel,change):
    from backend.app.email_delivery.transport import LocalEmailSink
    from backend.app.telegram.transport import LocalTelegramSink
    w,a,b=telegram_graph;ready(w);restock(w)
    sink=LocalEmailSink() if channel=='EMAIL' else LocalTelegramSink();original=sink.submit
    reached=Event();release=Event()
    with w.databases.application.connect() as c:own_email=c.scalar(select(User.email).where(User.id==w.users[0]))
    def held(message):
        if channel=='TELEGRAM' or message.recipient==own_email:
            reached.set();assert release.wait(10)
        return original(message)
    monkeypatch.setattr(sink,'submit',held)
    def mutate():
        if change=='global_pause':settings(w,paused=True)
        elif change=='preference':settings(w,**{channel.lower()+'_enabled':False})
        elif change=='unsubscribe':assert w.call('delete','/api/watchlist/'+a['subscription_id']).status_code==204
        elif change=='revoke':assert w.call('post','/api/telegram/link/revoke',json={}).status_code==200
        elif change=='consent' and channel=='TELEGRAM':consent(w,False)
        else:
            values={'status':'DISABLED'} if change=='disable' else {'email_consented_at':None,'email_authorization_id':None}
            with w.databases.application.begin() as c:c.execute(update(User).where(User.id==w.users[0]).values(**values))
    with ThreadPoolExecutor(max_workers=2) as pool:
        running=pool.submit(process,w,sink) if channel=='EMAIL' else pool.submit(tg_process,w,sink)
        try:
            assert reached.wait(5)
            changing=pool.submit(mutate)
            changing.result(5) # Must complete BEFORE releasing the sink, not wait behind DB locks.
        finally:release.set()
        result=running.result(15)
    accepted=result.accepted if channel=='EMAIL' else result['accepted']
    assert accepted==(1 if channel=='EMAIL' else 0)
    own=next(r for r in rows(w) if r.channel==channel and r.recipient_id==w.users[0])
    assert own.state=='CANCELED' and own.claim_digest is None and own.delivered_at is None
    evidence=next(r for r in rows(w,NotificationDeliveryAttempt) if r.outbox_id==own.id)
    assert evidence.outcome=='TEST_AUTHORIZATION_REVOKED'


@pytest.mark.parametrize('phase',['claim','begin'])
def test_rollback_before_phase_commit_leaves_no_false_start_or_claim(email_graph,phase):
    w,a,b=email_graph;restock(w);service=engine_service(w)
    ticket=service.claim('EMAIL',limit=1)[0] if phase=='begin' else None
    def failed(session,context,instances):
        if session.connection().info.get('notification_delivery_phase')==phase:
            raise RuntimeError('FICTIONAL_PRIVATE_PHASE_FAILURE')
    event.listen(Session,'before_flush',failed)
    try:
        with pytest.raises(DeliveryFailure) as caught:
            service.claim('EMAIL',limit=20) if phase=='claim' else service.begin(ticket)
    finally:event.remove(Session,'before_flush',failed)
    assert 'FICTIONAL_PRIVATE' not in str(caught.value)
    jobs=[r for r in rows(w) if r.channel=='EMAIL']
    assert all(r.attempt_count==0 and r.dispatch_started_at is None for r in jobs)
    assert sum(r.claim_digest is not None for r in jobs)==int(phase=='begin')
    assert not rows(w,NotificationDeliveryAttempt)
