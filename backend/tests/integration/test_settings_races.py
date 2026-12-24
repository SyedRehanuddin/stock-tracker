"""Public controls under observed PostgreSQL contention, not timing guesses."""
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC,datetime
from threading import Event
from contextlib import contextmanager
import pytest
from sqlalchemy import select,update,event
from sqlalchemy.engine import Engine
from backend.app.database.models import User,UserSettings,UserSubscription,StockCheckAttempt,NotificationOutbox
from backend.app.notifications.coordination import coordinate
from backend.tests.integration.test_settings_postgresql import settings,tracking,read_rows,scheduled
from backend.tests.integration.test_settings_notifications import ready
from backend.tests.integration.test_telegram_postgresql import telegram_graph,email_graph,observations,watch,restock,rows,tg_process
from backend.tests.integration.test_email_postgresql import process
from backend.tests.integration.test_notification_races import observe_competing_statement,wait_for_lock

pytestmark=pytest.mark.db_integration


def barrier(monkeypatch,module,name):
    reached=Event();release=Event();original=getattr(module,name)
    def held(*args,**kwargs):
        reached.set();assert release.wait(10),'Controlled transaction was not released.'
        return original(*args,**kwargs)
    monkeypatch.setattr(module,name,held)
    return reached,release


def serialized(w,first,second,reached,release):
    with ThreadPoolExecutor(max_workers=2) as pool:
        initial=pool.submit(first)
        try:
            assert reached.wait(5),'First transaction did not reach controlled boundary.'
            with observe_competing_statement(w) as waiting:
                competing=pool.submit(second);waiting()
        finally:release.set()
        return initial.result(15),competing.result(15)


@pytest.mark.parametrize('scope',['settings','tracking'])
def test_disjoint_public_patches_serialize_without_lost_changes(observations,monkeypatch,scope):
    w,a,b=observations
    if scope=='settings':
        from backend.app.settings import service
        reached,release=barrier(monkeypatch,service,'effective_settings')
        first=lambda:settings(w,paused=True)
        second=lambda:settings(w,email_enabled=False)
    else:
        from backend.app.watchlist import service
        reached,release=barrier(monkeypatch,service,'tracking_response')
        first=lambda:tracking(w,a,paused=True)
        second=lambda:tracking(w,a,interval_seconds=1200)
    serialized(w,first,second,reached,release)
    if scope=='settings':
        saved=read_rows(w,UserSettings);assert len(saved)==1 and saved[0].paused and not saved[0].email_enabled
    else:
        saved=next(s for s in read_rows(w,UserSubscription) if str(s.id)==a['subscription_id'])
        assert saved.status=='PAUSED' and saved.check_interval_seconds==1200


@pytest.mark.parametrize('patch_first',[False,True])
def test_default_patch_and_add_use_one_committed_default_boundary(watch,monkeypatch,patch_first):
    w=watch
    if patch_first:
        from backend.app.settings import service
        reached,release=barrier(monkeypatch,service,'effective_settings')
        first=lambda:settings(w,default_check_interval_seconds=1800)
        second=w.add
    else:
        from backend.app.watchlist import service
        reached,release=barrier(monkeypatch,service,'entry_response')
        first=w.add
        second=lambda:settings(w,default_check_interval_seconds=1800)
    serialized(w,first,second,reached,release)
    assert read_rows(w,UserSubscription)[0].check_interval_seconds==(1800 if patch_first else 900)
    assert read_rows(w,UserSettings)[0].default_check_interval_seconds==1800


def test_read_endpoints_need_no_coordination_write_lock_and_do_not_insert(observations):
    w,a,b=observations
    with ThreadPoolExecutor(max_workers=2) as pool:
        with w.databases.application.begin() as c:
            coordinate(c)
            reads=[pool.submit(w.call,'get',path) for path in ('/api/settings','/api/watchlist/'+a['subscription_id']+'/tracking')]
            assert all(f.result(5).status_code==200 for f in reads)
    assert not read_rows(w,UserSettings)


@pytest.mark.parametrize('scope',['global','individual'])
def test_scheduler_first_commits_then_public_pause_preserves_shared_owner_progress(observations,monkeypatch,scope):
    from backend.app.observations.execution import MockCheckExecutor
    w,a,b=observations;now=datetime(2030,1,1,tzinfo=UTC)
    reached,release=barrier(monkeypatch,MockCheckExecutor,'check_in_session')
    pause=lambda:settings(w,paused=True) if scope=='global' else tracking(w,a,paused=True)
    result,_=serialized(w,lambda:scheduled(w,now),pause,reached,release)
    assert result.persisted_checks==1 and len(read_rows(w,StockCheckAttempt))==1
    assert len({s.next_check_at for s in read_rows(w,UserSubscription)})==1
    assert scheduled(w,now).persisted_checks==0


@pytest.mark.parametrize('scope',['global','individual'])
def test_public_pause_first_blocks_scheduler_then_excludes_only_paused_owner(observations,monkeypatch,scope):
    w,a,b=observations;now=datetime(2030,1,1,tzinfo=UTC)
    original_due={s.user_id:s.next_check_at for s in read_rows(w,UserSubscription)}
    if scope=='global':
        from backend.app.settings import service
        reached,release=barrier(monkeypatch,service,'effective_settings');pause=lambda:settings(w,paused=True)
    else:
        from backend.app.watchlist import service
        reached,release=barrier(monkeypatch,service,'tracking_response');pause=lambda:tracking(w,a,paused=True)
    _,result=serialized(w,pause,lambda:scheduled(w,now),reached,release)
    assert result.persisted_checks==1
    by_user={s.user_id:s.next_check_at for s in read_rows(w,UserSubscription)}
    assert by_user[w.users[0]]==original_due[w.users[0]] and by_user[w.users[1]]>original_due[w.users[1]]


@pytest.mark.parametrize('scope',['settings','tracking'])
def test_account_disable_is_rechecked_after_actual_user_lock_wait(observations,scope):
    w,a,b=observations;started=Event();pids=[]
    def capture(c,cursor,sql,parameters,context,many):
        if not pids and 'stocktracker.users' in sql and 'FOR UPDATE' in sql:
            pids.append(c.connection.driver_connection.info.backend_pid);started.set()
    with ThreadPoolExecutor(max_workers=1) as pool:
        with w.databases.application.begin() as c:
            c.execute(select(User.id).where(User.id==w.users[0]).with_for_update())
            event.listen(Engine,'before_cursor_execute',capture)
            try:
                path='/api/settings' if scope=='settings' else '/api/watchlist/'+a['subscription_id']+'/tracking'
                changing=pool.submit(w.call,'patch',path,json={'paused':True})
                assert started.wait(5);wait_for_lock(w,pids[0])
                c.execute(update(User).where(User.id==w.users[0]).values(status='DISABLED'))
            finally:event.remove(Engine,'before_cursor_execute',capture)
        assert changing.result(10).status_code==401
    assert not read_rows(w,UserSettings) and all(s.status=='ACTIVE' for s in read_rows(w,UserSubscription))


@pytest.mark.parametrize('patch_first',[False,True])
def test_tracking_and_unsubscribe_never_resurrect_removed_subscription(observations,monkeypatch,patch_first):
    from backend.app.watchlist import service
    w,a,b=observations;path='/api/watchlist/'+a['subscription_id']
    patch=lambda:w.call('patch',path+'/tracking',json={'paused':True})
    remove=lambda:w.call('delete',path)
    reached,release=barrier(monkeypatch,service,'tracking_response' if patch_first else 'cancel_subscription')
    one,two=serialized(w,patch if patch_first else remove,remove if patch_first else patch,reached,release)
    assert [one.status_code,two.status_code]==([200,204] if patch_first else [204,404])
    assert patch().status_code==404 and len(read_rows(w,UserSubscription))==1


@pytest.mark.parametrize('patch_first',[False,True])
def test_event_selection_and_public_preferences_have_a_serialized_snapshot(observations,monkeypatch,patch_first):
    from backend.app.events import storage
    from backend.app.settings import service
    from backend.tests.integration.test_observation_postgresql import run
    w,a,b=observations;run(w);run(w)
    module,name=(service,'effective_settings') if patch_first else (storage,'capture_recipients')
    reached,release=barrier(monkeypatch,module,name)
    patch=lambda:settings(w,notifications_enabled=False)
    check=lambda:run(w)
    serialized(w,patch if patch_first else check,check if patch_first else patch,reached,release)
    assert {r.recipient_id for r in rows(w)}==({w.users[1]} if patch_first else set(w.users))
    assert all(r.state=='PENDING' for r in rows(w))


@pytest.mark.parametrize('channel',['EMAIL','TELEGRAM'])
@pytest.mark.parametrize('patch_first',[False,True])
def test_public_preferences_serialize_with_local_channel_processing(telegram_graph,monkeypatch,channel,patch_first):
    from backend.app.email_delivery.transport import LocalEmailSink
    from backend.app.telegram.transport import LocalTelegramSink
    from backend.app.settings import service
    w,a,b=telegram_graph;ready(w);restock(w)
    sink=LocalEmailSink() if channel=='EMAIL' else LocalTelegramSink()
    processing=lambda:process(w,sink) if channel=='EMAIL' else tg_process(w,sink)
    patch=lambda:settings(w,**{channel.lower()+'_enabled':False})
    if patch_first:reached,release=barrier(monkeypatch,service,'effective_settings')
    else:
        from backend.app.notification_delivery import service as delivery
        reached=Event();release=Event();original=delivery.finalize
        def held(session,job,outcome,now):
            if job.recipient_id==w.users[0] and job.channel==channel:
                reached.set();assert release.wait(10)
            return original(session,job,outcome,now)
        monkeypatch.setattr(delivery,'finalize',held)
    serialized(w,patch if patch_first else processing,processing if patch_first else patch,reached,release)
    own=next(r for r in rows(w) if r.recipient_id==w.users[0] and r.channel==channel)
    assert own.state==('CANCELED' if patch_first else 'TEST_ACCEPTED') and own.delivered_at is None
    settings(w,**{channel.lower()+'_enabled':True})
    assert (process(w,LocalEmailSink()).attempted if channel=='EMAIL' else tg_process(w)['attempted'])==0
