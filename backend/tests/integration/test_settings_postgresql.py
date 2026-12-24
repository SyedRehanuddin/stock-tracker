"""Public settings controls against guarded fictional PostgreSQL records."""
from datetime import UTC,datetime,timedelta
from uuid import uuid4
import pytest
from sqlalchemy import select,update,delete,func
from sqlalchemy.orm import Session
from backend.app.database.models import User,UserSettings,UserSubscription,StockCheckAttempt,NotificationOutbox,Product
from backend.tests.integration.test_observation_postgresql import observations,watch,run

pytestmark=pytest.mark.db_integration


def settings(w,who=0,**changes):
    response=w.call('patch','/api/settings',who=who,json=changes)
    assert response.status_code==200
    assert response.headers['cache-control']=='no-store'
    return response.json()


def tracking(w,entry,who=0,**changes):
    response=w.call('patch','/api/watchlist/'+entry['subscription_id']+'/tracking',who=who,json=changes)
    assert response.status_code==200
    assert response.headers['cache-control']=='no-store'
    return response.json()


def read_rows(w,model):
    with Session(w.databases.application) as session:return session.scalars(select(model)).all()


def test_missing_settings_get_returns_exact_defaults_without_inserting(watch):
    w=watch
    for _ in range(2):
        response=w.call('get','/api/settings');assert response.status_code==200
        assert response.headers['cache-control']=='no-store'
        data=response.json()
        assert {k:v for k,v in data.items() if k!='capabilities'}=={'paused':False,'notifications_enabled':True,
            'email_enabled':True,'telegram_enabled':False,'notification_mode':'CHANGE_ONLY','default_check_interval_seconds':900}
        assert data['capabilities']['every_check_supported'] is False
    assert not read_rows(w,UserSettings)


def test_partial_patch_creates_only_own_settings_and_preserves_omitted_fields(watch):
    w=watch
    assert settings(w,paused=True)['paused'] is True
    result=settings(w,telegram_enabled=True)
    assert result['paused'] is True and result['telegram_enabled'] is True and result['email_enabled'] is True
    assert w.call('get','/api/settings',who=1).json()['paused'] is False
    assert len(read_rows(w,UserSettings))==1
    user=next(u for u in read_rows(w,User) if u.id==w.users[0])
    assert user.email_verified_at is None and user.email_authorization_id is None
    assert not read_rows(w,StockCheckAttempt) and not read_rows(w,NotificationOutbox)


def test_default_affects_new_subscriptions_only_and_legacy_mode_is_honest(watch):
    w=watch;first=w.add().json()
    settings(w,default_check_interval_seconds=1200)
    second=w.add(product='SIM-ORBIT-MOUSE').json()
    by_id={str(s.id):s for s in read_rows(w,UserSubscription)}
    assert by_id[first['subscription_id']].check_interval_seconds==900
    assert by_id[second['subscription_id']].check_interval_seconds==1200
    with w.databases.application.begin() as c:c.execute(update(UserSettings).where(UserSettings.user_id==w.users[0]).values(notification_mode='EVERY_CHECK'))
    response=settings(w,email_enabled=False)
    assert response['notification_mode']=='EVERY_CHECK' and response['capabilities']['every_check_supported'] is False
    assert w.call('patch','/api/settings',json={'notification_mode':'EVERY_CHECK'}).status_code==422
    assert settings(w,notification_mode='CHANGE_ONLY')['notification_mode']=='CHANGE_ONLY'


@pytest.mark.parametrize('admin',[False,True])
def test_tracking_foreign_and_missing_are_same_safe_404_without_admin_bypass(watch,admin):
    w=watch;entry=w.add(who=1).json()
    if admin:
        with w.databases.application.begin() as c:c.execute(update(User).where(User.id==w.users[0]).values(role='ADMIN'))
    for method in ('get','patch'):
        args={'json':{'paused':True}} if method=='patch' else {}
        foreign=w.call(method,'/api/watchlist/'+entry['subscription_id']+'/tracking',**args)
        missing=w.call(method,'/api/watchlist/'+str(uuid4())+'/tracking',**args)
        assert foreign.status_code==missing.status_code==404 and foreign.json()==missing.json()=={'detail':'Watchlist entry not found.'}
    assert w.call('get','/api/settings',params={'user_id':str(w.users[1])}).json()['paused'] is False


def test_tracking_controls_preserve_due_fairness_visibility_and_shared_identity(observations):
    w,a,b=observations
    before=next(s for s in read_rows(w,UserSubscription) if str(s.id)==a['subscription_id'])
    result=tracking(w,a,paused=True,interval_seconds=60)
    assert result['status']=='PAUSED' and result['paused'] is True and result['interval_seconds']==60
    assert datetime.fromisoformat(result['next_check_at'].replace('Z','+00:00'))==before.next_check_at
    assert len(w.call('get','/api/watchlist').json()['items'])==1
    assert tracking(w,a,paused=True)==result
    resumed=tracking(w,a,paused=False)
    assert resumed['status']=='ACTIVE' and resumed['next_check_at']==result['next_check_at']
    other=w.call('get','/api/watchlist/'+b['subscription_id']+'/tracking',who=1).json()
    assert other['status']=='ACTIVE' and other['interval_seconds']==900
    assert all(u.scheduler_turn==0 for u in read_rows(w,User))
    assert not read_rows(w,StockCheckAttempt) and not read_rows(w,NotificationOutbox)


@pytest.mark.parametrize('data',[{}, {'paused':None},{'email_enabled':1},{'telegram_enabled':'true'},
    {'default_check_interval_seconds':59},{'default_check_interval_seconds':True},{'default_check_interval_seconds':'900'},
    {'notification_mode':'EVERY_CHECK'},{'user_id':'FICTIONAL_PRIVATE'},{'email_authorization_id':'FICTIONAL_PRIVATE'},
    {'role':'ADMIN'},{'email_verified_digest':'FICTIONAL_PRIVATE'}])
def test_public_settings_validation_never_echoes_or_writes_private_input(watch,data):
    response=watch.call('patch','/api/settings',json=data)
    assert response.status_code==422 and response.json()=={'detail':'Invalid request.'}
    assert 'FICTIONAL_PRIVATE' not in response.text and response.headers['cache-control']=='no-store'
    assert not read_rows(watch,UserSettings)


@pytest.mark.parametrize('mode',['expired','revoked','disabled'])
def test_settings_and_tracking_reject_inactive_authentication(observations,mode):
    from backend.app.auth.models import AuthSession
    w,a,b=observations
    with w.databases.application.begin() as c:
        if mode=='disabled':c.execute(update(User).where(User.id==w.users[0]).values(status='DISABLED'))
        else:c.execute(update(AuthSession).where(AuthSession.user_id==w.users[0]).values(**{
            'expired':{'created_at':datetime(2019,12,31,tzinfo=UTC),'expires_at':datetime(2020,1,1,tzinfo=UTC)},
            'revoked':{'revoked_at':func.clock_timestamp()}}[mode]))
    for method,path,args in [('get','/api/settings',{}),('patch','/api/settings',{'json':{'paused':True}}),
        ('get','/api/watchlist/'+a['subscription_id']+'/tracking',{}),
        ('patch','/api/watchlist/'+a['subscription_id']+'/tracking',{'json':{'paused':True}})]:
        response=w.call(method,path,**args)
        assert response.status_code==401 and response.json()=={'detail':'Authentication required.'}
    assert not read_rows(w,UserSettings)


def test_legacy_default_is_read_honestly_but_not_propagated_to_new_rapid_subscriptions(watch):
    w=watch
    with w.databases.application.begin() as c:c.execute(UserSettings.__table__.insert().values(user_id=w.users[0],default_check_interval_seconds=1))
    assert w.call('get','/api/settings').json()['default_check_interval_seconds']==1
    assert w.add().status_code==409
    assert not read_rows(w,UserSubscription) and not read_rows(w,Product)
    settings(w,default_check_interval_seconds=60)
    assert w.add().status_code==201 and read_rows(w,UserSubscription)[0].check_interval_seconds==60


def test_paused_subscription_counts_towards_capacity_and_bad_uuid_is_sanitized(watch):
    from backend.app.watchlist.config import WatchlistSettings
    w=watch;w.app.state.watchlist_settings=WatchlistSettings(1)
    entry=w.add().json();tracking(w,entry,paused=True)
    assert w.add(product='SIM-ORBIT-MOUSE').status_code==409
    assert w.call('patch','/api/watchlist/FICTIONAL_BAD_UUID/tracking',json={'paused':True}).json()=={'detail':'Invalid request.'}
    assert len(w.call('get','/api/watchlist').json()['items'])==1


@pytest.mark.parametrize('scope',['settings','tracking'])
def test_infrastructure_errors_are_sanitized_and_flushed_mutations_roll_back(observations,monkeypatch,scope):
    w,a,b=observations
    def failed(*args):raise RuntimeError('FICTIONAL_PRIVATE_DATABASE_TOKEN')
    if scope=='settings':
        from backend.app.settings import service
        monkeypatch.setattr(service,'effective_settings',failed)
        response=w.call('patch','/api/settings',json={'paused':True})
        assert not read_rows(w,UserSettings)
    else:
        from backend.app.watchlist import service
        monkeypatch.setattr(service,'tracking_response',failed)
        response=w.call('patch','/api/watchlist/'+a['subscription_id']+'/tracking',json={'paused':True})
        assert all(s.status=='ACTIVE' for s in read_rows(w,UserSubscription))
    assert response.status_code==503 and response.json()=={'detail':'Authentication service unavailable.'}
    assert 'FICTIONAL_PRIVATE' not in response.text and response.headers['cache-control']=='no-store'


def scheduled(w,now,batch=50):
    from backend.app.scheduler.service import Scheduler
    return Scheduler(w.databases.app_target,clock=lambda:now,batch_size=batch).cycle()


@pytest.mark.parametrize('mode',['global','individual','both'])
def test_public_pause_and_resume_control_shared_scheduler_owners_independently(observations,mode):
    w,a,b=observations;now=datetime(2030,1,1,tzinfo=UTC)
    before={s.user_id:s.next_check_at for s in read_rows(w,UserSubscription)}
    if mode in {'global','both'}:settings(w,paused=True)
    if mode in {'individual','both'}:tracking(w,a,paused=True)
    result=scheduled(w,now);assert result.persisted_checks==1
    after={s.user_id:s.next_check_at for s in read_rows(w,UserSubscription)}
    assert after[w.users[0]]==before[w.users[0]] and after[w.users[1]]==now+timedelta(seconds=900)
    assert next(u.scheduler_turn for u in read_rows(w,User) if u.id==w.users[0])==0
    if mode in {'global','both'}:settings(w,paused=False)
    if mode in {'individual','both'}:tracking(w,a,paused=False)
    assert scheduled(w,now).persisted_checks==1
    assert scheduled(w,now).persisted_checks==0
    assert len(read_rows(w,StockCheckAttempt))==2


@pytest.mark.parametrize('interval',[60,3600,2147483647])
def test_interval_change_affects_only_next_completion_and_each_shared_owner(interval,observations):
    w,a,b=observations;now=datetime(2030,1,1,tzinfo=UTC)
    scheduled(w,now)
    original=next(s.next_check_at for s in read_rows(w,UserSubscription) if str(s.id)==a['subscription_id'])
    tracking(w,a,interval_seconds=interval)
    assert next(s.next_check_at for s in read_rows(w,UserSubscription) if str(s.id)==a['subscription_id'])==original
    assert scheduled(w,now+timedelta(seconds=899)).persisted_checks==0
    completed=now+timedelta(seconds=900);assert scheduled(w,completed).persisted_checks==1
    by_user={s.user_id:s for s in read_rows(w,UserSubscription)}
    assert by_user[w.users[0]].next_check_at==completed+timedelta(seconds=interval)
    assert by_user[w.users[1]].next_check_at==completed+timedelta(seconds=900)


def test_settings_controls_preserve_retry_cooldown_and_sponsor_fairness(observations,monkeypatch):
    from backend.app.observations.execution import MockCheckExecutor
    w,a,b=observations;now=datetime(2030,1,1,tzinfo=UTC)
    original=MockCheckExecutor.check_in_session
    def failed(*args):raise RuntimeError('FICTIONAL_FAILURE')
    monkeypatch.setattr(MockCheckExecutor,'check_in_session',failed)
    result=scheduled(w,now);assert result.failures==1 and result.persisted_checks==0
    product=read_rows(w,Product)[0];turns={u.id:u.scheduler_turn for u in read_rows(w,User)}
    tracking(w,a,interval_seconds=60,paused=True);settings(w,paused=True)
    tracking(w,a,paused=False);settings(w,paused=False)
    assert {u.id:u.scheduler_turn for u in read_rows(w,User)}==turns
    assert read_rows(w,Product)[0].scheduler_retry_at==product.scheduler_retry_at
    monkeypatch.setattr(MockCheckExecutor,'check_in_session',original)
    assert scheduled(w,now+timedelta(seconds=29)).persisted_checks==0
    assert scheduled(w,now+timedelta(seconds=30)).persisted_checks==1


def test_tracking_partial_updates_preserve_legacy_interval_and_other_fields(observations):
    w,a,b=observations
    with w.databases.application.begin() as c:
        c.execute(update(UserSubscription).where(UserSubscription.user_id==w.users[0]).values(check_interval_seconds=1))
    assert tracking(w,a,paused=True)['interval_seconds']==1
    changed=tracking(w,a,interval_seconds=1800)
    assert changed['paused'] is True and changed['interval_seconds']==1800
    assert tracking(w,a,paused=False)['interval_seconds']==1800
