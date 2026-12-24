"""Real PostgreSQL transaction interleavings, not process-memory eligibility."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from time import sleep,monotonic
from contextlib import contextmanager
import pytest
from sqlalchemy import delete,select,update,event,text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session
from backend.tests.integration.test_notifications_postgresql import observations,watch,rows,run,ORBIT
from backend.app.database.models import User,UserSubscription,UserSettings,NotificationOutbox,StockEvent,Product,StockCheckAttempt

pytestmark=pytest.mark.db_integration


def wait_for_lock(w,pid,*,timeout=5):
    deadline=monotonic()+timeout
    while monotonic()<deadline:
        with w.databases.application.connect() as c:
            waiting=c.scalar(text("SELECT EXISTS(SELECT 1 FROM pg_locks WHERE pid=:pid AND NOT granted AND (locktype='transactionid' OR (locktype='relation' AND relation IN ('stocktracker.users'::regclass,'stocktracker.user_settings'::regclass,'stocktracker.user_subscriptions'::regclass))))"),{'pid':pid})
        if waiting:return
        sleep(.01)
    raise AssertionError('Competing backend did not wait on a PostgreSQL lock.')


@contextmanager
def observe_competing_statement(w):
    started=Event();pids=[]
    def capture(connection,cursor,statement,parameters,context,executemany):
        sql=statement.lstrip().upper()
        prefixes=('LOCK TABLE STOCKTRACKER.USER_SETTINGS','UPDATE STOCKTRACKER.USERS','UPDATE STOCKTRACKER.USER_SUBSCRIPTIONS','INSERT INTO STOCKTRACKER.USER_SETTINGS')
        if not pids and sql.startswith(prefixes):
            pids.append(connection.connection.driver_connection.info.backend_pid);started.set()
    def assert_waiting():
        assert started.wait(5),'Competing statement did not reach SQL execution.'
        wait_for_lock(w,pids[0])
    event.listen(Engine,'before_cursor_execute',capture)
    try:yield assert_waiting
    finally:event.remove(Engine,'before_cursor_execute',capture)


def test_wait_probe_rejects_an_idle_backend(observations):
    from sqlalchemy import text
    w,a,b=observations
    with w.databases.application.connect() as c:
        pid=c.scalar(text('SELECT pg_backend_pid()'))
        with pytest.raises(AssertionError,match='did not wait on a PostgreSQL lock'):
            wait_for_lock(w,pid,timeout=.05)


def mutation(w,change):
    if change=='unsubscribe':
        sid=next(s.id for s in rows(w,UserSubscription) if s.user_id==w.users[0])
        assert w.call('delete','/api/watchlist/'+str(sid)).status_code==204
        return
    with w.databases.application.begin() as c:apply_change(c,w,change)


def apply_change(c,w,change):
    if change=='disable':c.execute(update(User).where(User.id==w.users[0]).values(status='DISABLED'))
    elif change=='pause':c.execute(update(UserSubscription).where(UserSubscription.user_id==w.users[0]).values(status='PAUSED'))
    elif change=='settings':c.execute(UserSettings.__table__.insert().values(user_id=w.users[0],notifications_enabled=False))
    elif change=='unsubscribe':
        from backend.app.notifications.coordination import coordinate
        from backend.app.notifications.storage import cancel_subscription
        coordinate(c)
        sid=c.scalar(select(UserSubscription.id).where(UserSubscription.user_id==w.users[0]))
        cancel_subscription(c,sid);c.execute(delete(UserSubscription).where(UserSubscription.id==sid))


@pytest.mark.parametrize('change',['disable','pause','settings','unsubscribe'])
def test_event_first_captures_original_audience_then_changes_suppress_work(observations,monkeypatch,change):
    from backend.app.notifications import storage
    from backend.app.notifications.service import pending
    w,a,b=observations;run(w);run(w)
    selected=Event();release=Event();original=storage.capture_recipients
    # events.storage imported the function; pause exactly at the selection boundary.
    from backend.app.events import storage as event_storage
    def controlled(*args):
        selected.set();assert release.wait(10)
        return original(*args)
    monkeypatch.setattr(event_storage,'capture_recipients',controlled)
    with ThreadPoolExecutor(max_workers=2) as pool:
        check=pool.submit(run,w)
        try:
            assert selected.wait(5)
            with observe_competing_statement(w) as assert_waiting:
                changing=pool.submit(mutation,w,change)
                assert_waiting()
        finally:release.set()
        assert check.result(10).sequence==3;changing.result(10)
    saved=rows(w,NotificationOutbox);assert len(saved)==2
    own=next(r for r in saved if r.recipient_id==w.users[0])
    if change=='unsubscribe':assert own.state=='CANCELED' and own.subscription_id is None
    else:
        with Session(w.databases.application) as session:
            assert next(r for r in pending(session) if r.recipient_id==w.users[0]).eligible_now is False


@pytest.mark.parametrize('change',['disable','pause','settings','unsubscribe'])
def test_mutation_first_blocks_check_then_new_boundary_excludes_recipient(observations,change):
    w,a,b=observations;run(w);run(w)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with w.databases.application.begin() as c:
            apply_change(c,w,change)
            with observe_competing_statement(w) as assert_waiting:
                checking=pool.submit(run,w)
                assert_waiting()
        assert checking.result(10).sequence==3
    assert {r.recipient_id for r in rows(w,NotificationOutbox)}=={w.users[1]}


def test_subscribe_waiting_behind_event_never_receives_that_event(observations,monkeypatch):
    from backend.app.events import storage as event_storage
    w,a,b=observations
    assert w.call('delete','/api/watchlist/'+b['subscription_id'],who=1).status_code==204
    run(w);run(w);selected=Event();release=Event();original=event_storage.capture_recipients
    def controlled(*args):selected.set();assert release.wait(10);return original(*args)
    monkeypatch.setattr(event_storage,'capture_recipients',controlled)
    with ThreadPoolExecutor(max_workers=2) as pool:
        checking=pool.submit(run,w)
        try:
            assert selected.wait(5)
            with observe_competing_statement(w) as assert_waiting:
                adding=pool.submit(w.add,who=1,product=ORBIT)
                assert_waiting()
        finally:release.set()
        checking.result(10);assert adding.result(10).status_code==201
    assert {r.recipient_id for r in rows(w,NotificationOutbox)}=={w.users[0]}
    run(w);assert len(rows(w,NotificationOutbox))==1


def test_product_identity_is_revalidated_after_owner_locks(observations,monkeypatch):
    from backend.app.observations import execution
    w,a,b=observations;original=execution.lock_accounts
    def changed(session,product_id):
        original(session,product_id)
        # Trusted Product maintenance can run without touching eligibility tables.
        with w.databases.application.begin() as c:
            c.execute(update(Product).where(Product.id==product_id).values(external_id='SIM-NEBULA-KEYBOARD'))
    monkeypatch.setattr(execution,'lock_accounts',changed)
    with pytest.raises(execution.CheckExecutionError):run(w)
    assert not rows(w,StockCheckAttempt) and not rows(w,StockEvent) and not rows(w,NotificationOutbox)
