"""Actual HTTP persistence and guarded independent-process crash recovery."""
import json,os,subprocess,sys,time
from datetime import timedelta
from sqlalchemy import update,select
import pytest
from backend.app.database.models import User,UserSettings,UserSubscription,StockCheckAttempt,TelegramBinding
from backend.tests.integration.test_telegram_postgresql import telegram_graph,email_graph,observations,watch,restock,rows
from backend.tests.integration.test_settings_notifications import ready
from backend.tests.integration.test_settings_postgresql import settings,tracking,read_rows
from backend.tests.integration.test_auth_http import local_server,request
from backend.tests.integration.test_events_processes_http import environment,competing
from backend.tests.integration.test_email_processes_http import GUARD

pytestmark=pytest.mark.db_integration
WORKER=GUARD+"""
from backend.app.scheduler.worker import main
raise SystemExit(main(['--target','test','--once']))
"""


def worker_command(prefix=''):
    return [sys.executable,'-u','-c',prefix+'\n'+WORKER]


def kill_at_boundary(w,code,ready_path,**private_environment):
    env=environment(w);env.update(private_environment);env['FICTIONAL_SETTINGS_READY']=str(ready_path)
    child=subprocess.Popen([sys.executable,'-u','-c',GUARD+'\n'+code],env=env,
        stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    try:
        deadline=time.monotonic()+15
        while not ready_path.exists() and child.poll() is None and time.monotonic()<deadline:time.sleep(.02)
        assert ready_path.exists(),'Child did not reach controlled flush; private output withheld.'
        assert ready_path.read_text(encoding='utf-8')=='flushed'
        child.kill();child.communicate(timeout=5)
    finally:
        if child.poll() is None:child.kill();child.communicate(timeout=5)


def test_actual_http_controls_are_private_owner_only_and_persist_across_server_restart(observations):
    w,a,b=observations;own='/api/watchlist/'+a['subscription_id']+'/tracking'
    other='/api/watchlist/'+b['subscription_id']+'/tracking'
    with local_server(w.databases.app_target.settings) as base:
        for method,path,payload in [('GET','/api/settings',None),('PATCH','/api/settings',{'paused':True}),
            ('GET',own,None),('PATCH',own,{'paused':True})]:
            status,data,headers=request(base,path,method=method,payload=payload)
            assert status==401 and headers['Cache-Control']=='no-store'
        status,defaults,headers=request(base,'/api/settings',token=w.tokens[0])
        assert status==200 and defaults['default_check_interval_seconds']==900
        assert set(defaults)=={'paused','notifications_enabled','email_enabled','telegram_enabled',
            'notification_mode','default_check_interval_seconds','capabilities'}
        assert not read_rows(w,UserSettings)
        payload={'paused':True,'default_check_interval_seconds':1800,'email_enabled':False,'telegram_enabled':True}
        assert request(base,'/api/settings',method='PATCH',payload=payload,token=w.tokens[0])[0]==200
        before=request(base,own,token=w.tokens[0])[1]
        status,patched,headers=request(base,own,method='PATCH',payload={'paused':True,'interval_seconds':60},token=w.tokens[0])
        assert status==200 and headers['Cache-Control']=='no-store' and patched['next_check_at']==before['next_check_at']
        assert set(patched)=={'subscription_id','status','paused','interval_seconds','next_check_at'}
        for method in ('GET','PATCH'):
            assert request(base,other,method=method,payload={'paused':True} if method=='PATCH' else None,token=w.tokens[0])[0]==404
        assert request(base,'/api/settings',method='PATCH',payload={'email_authorization_id':'FICTIONAL_PRIVATE'},token=w.tokens[0])[1]=={'detail':'Invalid request.'}
        account=request(base,'/api/auth/me',token=w.tokens[0])[1]
        assert set(account)=={'id','email','role','status','created_at'}
        assert request(base,'/api/settings/check-now',method='POST',payload={},token=w.tokens[0])[0]==404
        assert request(base,'/api/watchlist',method='POST',payload={'namespace':'amazon','product_id':'B012345678'},token=w.tokens[0])[0]==422
    with local_server(w.databases.app_target.settings) as base:
        assert request(base,'/api/settings',token=w.tokens[0])[1]['paused'] is True
        assert request(base,own,token=w.tokens[0])[1]==patched
        assert request(base,'/api/settings',token=w.tokens[1])[1]['paused'] is False
        with w.databases.application.begin() as c:c.execute(update(User).where(User.id==w.users[0]).values(role='ADMIN'))
        assert request(base,other,method='PATCH',payload={'paused':True},token=w.tokens[0])[0]==404
        assert request(base,'/health')[1]=={'status':'ok','app':'StockTracker V2'}
        assert request(base,'/api/auth/logout',method='POST',token=w.tokens[0])[0]==204
        assert request(base,'/api/settings',token=w.tokens[0])[0]==401
    assert not read_rows(w,StockCheckAttempt)


def test_independent_workers_keep_committed_controls_after_kill_and_restart(observations,tmp_path):
    w,a,b=observations;settings(w,paused=True);tracking(w,b,who=1,interval_seconds=1200)
    due={s.user_id:s.next_check_at for s in read_rows(w,UserSubscription)}
    turns={u.id:u.scheduler_turn for u in read_rows(w,User)}
    code="""
import os,time
from pathlib import Path
from backend.app.observations.execution import MockCheckExecutor
from backend.app.scheduler.worker import main
original=MockCheckExecutor.check_in_session
def held(*args,**kwargs):
    result=original(*args,**kwargs)
    Path(os.environ['FICTIONAL_SETTINGS_READY']).write_text('flushed',encoding='utf-8')
    time.sleep(60)
    return result
MockCheckExecutor.check_in_session=held
raise SystemExit(main(['--target','test','--once']))
"""
    kill_at_boundary(w,code,tmp_path/'worker-flushed')
    assert not read_rows(w,StockCheckAttempt)
    assert {s.user_id:s.next_check_at for s in read_rows(w,UserSubscription)}==due
    assert {u.id:u.scheduler_turn for u in read_rows(w,User)}==turns
    result=competing(w,[worker_command()])[0];assert result['persisted_checks']==1
    after={s.user_id:s.next_check_at for s in read_rows(w,UserSubscription)}
    attempt=read_rows(w,StockCheckAttempt)[0]
    assert after[w.users[0]]==due[w.users[0]] and after[w.users[1]]>=attempt.check_completed_at+timedelta(seconds=1200)
    assert competing(w,[worker_command()])[0]['persisted_checks']==0
    assert w.call('get','/api/settings').json()['paused'] is True


def test_killed_settings_transaction_and_retry_never_restore_revoked_authorizations(telegram_graph,tmp_path):
    w,a,b=telegram_graph;ready(w)
    code="""
import os,time
from pathlib import Path
from backend.app.observations.config import ROOT,operator_target
from backend.app.database.session import build_engine
from backend.app.database.safety import assert_permissions
from backend.app.auth.service import AuthService
from backend.app.auth.config import AuthSettings
from backend.app.settings import service
from backend.app.settings.schemas import SettingsPatch
target=operator_target('test',env_file=ROOT/'.env');engine=build_engine(target.settings)
with engine.connect() as c:assert_permissions(c,target)
original=service.effective_settings
def held(row):
    result=original(row)
    Path(os.environ['FICTIONAL_SETTINGS_READY']).write_text('flushed',encoding='utf-8')
    time.sleep(60)
    return result
service.effective_settings=held
try:
    auth=AuthService(lambda:engine,lambda:AuthSettings())
    service.SettingsService(auth).patch(os.environ['FICTIONAL_SETTINGS_SESSION'],SettingsPatch(email_enabled=False,telegram_enabled=False))
finally:engine.dispose()
"""
    kill_at_boundary(w,code,tmp_path/'settings-flushed',FICTIONAL_SETTINGS_SESSION=w.tokens[0])
    saved=w.call('get','/api/settings').json();assert saved['email_enabled'] and saved['telegram_enabled']
    assert w.call('post','/api/telegram/link/revoke',json={}).status_code==200
    with w.databases.application.begin() as c:
        c.execute(update(User).where(User.id==w.users[0]).values(email_verified_at=None,email_verified_digest=None,
            email_consented_at=None,email_authorization_id=None))
    for enabled in (False,True):settings(w,email_enabled=enabled,telegram_enabled=enabled)
    restock(w)
    assert {r.channel for r in rows(w) if r.recipient_id==w.users[0]}=={'INTERNAL'}
    with w.databases.application.connect() as c:
        assert c.scalar(select(TelegramBinding.id).where(TelegramBinding.user_id==w.users[0],TelegramBinding.revoked_at.is_(None))) is None
