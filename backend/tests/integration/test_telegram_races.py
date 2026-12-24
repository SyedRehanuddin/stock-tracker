"""Real lock-wait evidence and rollback boundaries for Telegram test work."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from datetime import timedelta
import pytest
from sqlalchemy import update,select,func,event
from backend.app.database.models import TelegramBinding,TelegramLinkChallenge,NotificationOutbox,User
from backend.app.telegram.contracts import FictionalRecipient
from backend.app.telegram.transport import LocalTelegramSink
from backend.tests.integration.test_telegram_postgresql import (
    telegram_graph,email_graph,observations,watch,start,source,link,consent,telegram_ready,restock,rows,tg_process)
from backend.tests.integration.test_notification_races import observe_competing_statement

pytestmark=pytest.mark.db_integration


def test_concurrent_completion_consumes_challenge_once(telegram_graph):
    w,a,b=telegram_graph;adapter=source(w)
    proof=adapter.issue(account_id=w.users[0],challenge=start(w),recipient=FictionalRecipient('TEST_USER_1','TEST_CHAT_2'))
    with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(lambda _:adapter.consume(proof),range(2)))
    assert sorted(results)==['REJECTED','TEST_ONLY_LINKED'] and len(rows(w,TelegramBinding))==1


def test_competing_accounts_cannot_claim_same_private_chat(telegram_graph):
    w,a,b=telegram_graph;adapter=source(w)
    proofs=[adapter.issue(account_id=w.users[i],challenge=start(w,i),recipient=FictionalRecipient(f'TEST_USER_{i+1}','TEST_CHAT_9')) for i in range(2)]
    with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(adapter.consume,proofs))
    assert sorted(results)==['REJECTED','TEST_ONLY_LINKED'] and len(rows(w,TelegramBinding))==1


@pytest.mark.parametrize('change',['revoke','consent','unsubscribe','disable'])
def test_processing_first_serializes_revoke_and_account_changes(telegram_graph,monkeypatch,change):
    w,a,b=telegram_graph;telegram_ready(w);restock(w)
    from backend.app.notification_delivery import service
    sink=LocalTelegramSink();selected=Event();release=Event();original=service.finalize
    def paused(session,job,outcome,now):
        if job.recipient_id==w.users[0] and job.channel=='TELEGRAM':
            selected.set();assert release.wait(10)
        return original(session,job,outcome,now)
    monkeypatch.setattr(service,'finalize',paused)
    def mutate():
        if change=='revoke':assert w.call('post','/api/telegram/link/revoke',json={}).status_code==200
        elif change=='consent':consent(w,False)
        elif change=='unsubscribe':assert w.call('delete','/api/watchlist/'+a['subscription_id']).status_code==204
        else:
            with w.databases.application.begin() as c:c.execute(update(User).where(User.id==w.users[0]).values(status='DISABLED'))
    with ThreadPoolExecutor(max_workers=2) as pool:
        processing=pool.submit(tg_process,w,sink)
        try:
            assert selected.wait(5)
            with observe_competing_statement(w) as waiting:changing=pool.submit(mutate);waiting()
        finally:release.set()
        assert processing.result(10)['accepted']==1;changing.result(10)
    assert tg_process(w)['attempted']==0
    job=next(r for r in rows(w) if r.channel=='TELEGRAM')
    assert job.state=='TEST_ACCEPTED' and job.delivered_at is None


def test_revoke_first_blocks_processing_and_cancels_pending(telegram_graph):
    from sqlalchemy.orm import Session
    from backend.app.notifications.coordination import coordinate
    from backend.app.telegram.service import cancel_pending
    w,a,b=telegram_graph;telegram_ready(w);restock(w)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with w.databases.application.begin() as c:
            coordinate(c)
            c.execute(update(TelegramBinding).where(TelegramBinding.user_id==w.users[0]).values(revoked_at=func.clock_timestamp()))
            cancel_pending(c,w.users[0])
            with observe_competing_statement(w) as waiting:processing=pool.submit(tg_process,w);waiting()
        assert processing.result(10)['attempted']==0
    assert next(r for r in rows(w) if r.channel=='TELEGRAM').state=='CANCELED'


def test_link_first_serializes_unsubscribe_and_retains_binding_without_retroactive_work(telegram_graph,monkeypatch):
    from backend.app.telegram import proof
    w,a,b=telegram_graph;selected=Event();release=Event();original=proof.active_binding
    def paused(*args):selected.set();assert release.wait(10);return original(*args)
    monkeypatch.setattr(proof,'active_binding',paused)
    with ThreadPoolExecutor(max_workers=2) as pool:
        linking=pool.submit(link,w)
        try:
            assert selected.wait(5)
            with observe_competing_statement(w) as waiting:
                deleting=pool.submit(w.call,'delete','/api/watchlist/'+a['subscription_id']);waiting()
        finally:release.set()
        assert linking.result(10)=='TEST_ONLY_LINKED' and deleting.result(10).status_code==204
    assert len(rows(w,TelegramBinding))==1 and not rows(w)


def test_proof_and_local_processing_failures_roll_back_then_recover(telegram_graph,monkeypatch):
    from backend.app.telegram import proof,processor
    w,a,b=telegram_graph;adapter=source(w)
    update_proof=adapter.issue(account_id=w.users[0],challenge=start(w),recipient=FictionalRecipient('TEST_USER_1','TEST_CHAT_2'))
    original=proof.consume_in_session
    def fail(*args):original(*args);raise RuntimeError('FICTIONAL_PRIVATE_FAILURE')
    monkeypatch.setattr(proof,'consume_in_session',fail)
    with pytest.raises(proof.TestProofError) as caught:adapter.consume(update_proof)
    assert 'FICTIONAL_PRIVATE' not in str(caught.value) and not rows(w,TelegramBinding)
    assert rows(w,TelegramLinkChallenge)[0].state=='PENDING'
    monkeypatch.setattr(proof,'consume_in_session',original)
    assert adapter.consume(update_proof)=='TEST_ONLY_LINKED';consent(w)
    from backend.app.database.models import UserSettings
    with w.databases.application.begin() as c:c.execute(UserSettings.__table__.insert().values(user_id=w.users[0],telegram_enabled=True))
    restock(w);sink=LocalTelegramSink();original_process=processor.LocalTelegramProcessor._process
    def fail_process(*args):original_process(*args);raise RuntimeError('FICTIONAL_PRIVATE_FAILURE')
    monkeypatch.setattr(processor.LocalTelegramProcessor,'_process',fail_process)
    with pytest.raises(processor.TelegramProcessingError):tg_process(w,sink)
    # The injected wrapper fails after the acknowledgment transaction committed.
    assert next(r for r in rows(w) if r.channel=='TELEGRAM').state=='TEST_ACCEPTED'
    monkeypatch.setattr(processor.LocalTelegramProcessor,'_process',original_process)
    assert tg_process(w,sink)['attempted']==0 and len(sink.messages)==1


def test_candidate_due_time_is_revalidated_after_selection(telegram_graph,monkeypatch):
    from backend.app.telegram import processor
    w,a,b=telegram_graph;telegram_ready(w);restock(w);original=processor.build_engine
    def factory(*args,**kwargs):
        engine=original(*args,**kwargs);changed=False
        def maintenance(c,cursor,statement,parameters,context,executemany):
            nonlocal changed
            if changed or 'FROM stocktracker.users' not in statement or 'FOR SHARE' not in statement:return
            changed=True
            with w.databases.application.begin() as other:other.execute(update(NotificationOutbox).where(NotificationOutbox.channel=='TELEGRAM').values(available_at=func.clock_timestamp()+timedelta(hours=1)))
        event.listen(engine,'before_cursor_execute',maintenance);return engine
    monkeypatch.setattr(processor,'build_engine',factory)
    assert tg_process(w)['attempted']==0
    assert next(r for r in rows(w) if r.channel=='TELEGRAM').state=='PENDING'


@pytest.mark.parametrize('boundary',['expiry','freshness'])
def test_fresh_proof_that_expires_during_observed_lock_wait_is_terminally_rejected(telegram_graph,boundary):
    from time import monotonic,sleep
    from backend.app.notifications.coordination import coordinate
    w,a,b=telegram_graph;token=start(w);adapter=source(w)
    with w.databases.application.begin() as c:
        now=c.scalar(select(func.clock_timestamp()))
        created=now-timedelta(minutes=10)+timedelta(seconds=1) if boundary=='expiry' else now-timedelta(minutes=3)
        c.execute(update(TelegramLinkChallenge).where(TelegramLinkChallenge.user_id==w.users[0]).values(
            created_at=created,expires_at=created+timedelta(minutes=10),window_started_at=created))
    occurred=now if boundary=='expiry' else now-timedelta(seconds=119)
    proof=adapter.issue(account_id=w.users[0],challenge=token,recipient=FictionalRecipient('TEST_USER_1','TEST_CHAT_2'),occurred_at=occurred)
    cutoff=created+timedelta(minutes=10) if boundary=='expiry' else occurred+timedelta(minutes=2)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with w.databases.application.begin() as c:
            coordinate(c)
            assert c.scalar(select(func.clock_timestamp()))<cutoff
            with observe_competing_statement(w) as waiting:completion=pool.submit(adapter.consume,proof);waiting()
            deadline=monotonic()+5
            while c.scalar(select(func.clock_timestamp()))<=cutoff:
                assert monotonic()<deadline;sleep(.02)
        assert completion.result(10)=='REJECTED'
    assert rows(w,TelegramLinkChallenge)[0].state=='FAILED' and not rows(w,TelegramBinding)
    assert adapter.consume(proof)=='REJECTED'
