"""Independent guarded local processes, termination/restart and actual HTTP."""
import json,os,subprocess,sys,time
import pytest
from backend.app.database.models import NotificationOutbox,TelegramBinding,TelegramLinkChallenge
from backend.tests.integration.test_telegram_postgresql import (
    telegram_graph,email_graph,observations,watch,telegram_ready,restock,rows,start,source)
from backend.tests.integration.test_events_processes_http import environment,competing
from backend.tests.integration.test_auth_http import local_server,request
from backend.tests.integration.test_email_processes_http import GUARD

pytestmark=pytest.mark.db_integration
PROCESS="""
import json
from backend.app.observations.config import operator_target,ROOT
from backend.app.telegram.processor import LocalTelegramProcessor
from backend.app.telegram.transport import LocalTelegramSink
target=operator_target('test',env_file=ROOT/'.env')
result=LocalTelegramProcessor(target,LocalTelegramSink()).run()
print(json.dumps(result))
"""


def command(prefix=''):return [sys.executable,'-u','-c',GUARD+'\n'+prefix+'\n'+PROCESS]


def invoke(w):
    child=subprocess.run(command(),env=environment(w),capture_output=True,text=True,timeout=25)
    assert child.returncode==0 and not child.stderr,'Local fictional Telegram process failed; private output withheld.'
    return json.loads(child.stdout)


def test_competing_local_processes_and_restart_do_not_duplicate_attempts(telegram_graph):
    w,a,b=telegram_graph;telegram_ready(w);restock(w)
    result=competing(w,[command()]*3)
    assert sum(r['accepted'] for r in result)==1 and all(r['externally_delivered']==0 for r in result)
    assert invoke(w)['attempted']==0
    job=next(r for r in rows(w) if r.channel=='TELEGRAM')
    assert job.state=='TEST_ACCEPTED' and job.attempt_count==1 and job.delivered_at is None


def test_kill_after_flushed_local_attempt_rolls_back_and_new_process_recovers(telegram_graph,tmp_path):
    w,a,b=telegram_graph;telegram_ready(w);restock(w);ready=tmp_path/'fictional-telegram-flushed'
    pause="""
import os,time
from pathlib import Path
from backend.app.notification_delivery import service
original=service.finalize
def paused(*args):
    result=original(*args)
    Path(os.environ['FICTIONAL_TELEGRAM_READY']).write_text('flushed')
    time.sleep(60)
    return result
service.finalize=paused
"""
    env=environment(w);env['FICTIONAL_TELEGRAM_READY']=str(ready)
    child=subprocess.Popen(command(pause),env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    try:
        deadline=time.monotonic()+15
        while not ready.exists() and child.poll() is None and time.monotonic()<deadline:time.sleep(.02)
        assert ready.exists(),'Local process did not reach fictional attempt; private output withheld.'
        child.kill();child.communicate(timeout=5)
    finally:
        if child.poll() is None:child.kill();child.communicate(timeout=5)
    job=next(r for r in rows(w) if r.channel=='TELEGRAM')
    assert job.state=='PENDING' and job.attempt_count==1 and job.dispatch_started_at is not None
    from datetime import timedelta
    from backend.tests.integration.test_notification_delivery_postgresql import engine_service,clock_after_work
    now=clock_after_work(w)[0]+timedelta(seconds=31)
    assert engine_service(w,lambda:now).recover(channel='TELEGRAM')['ambiguous']==1
    assert invoke(w)['attempted']==0
    job=next(r for r in rows(w) if r.channel=='TELEGRAM')
    assert job.state=='FAILED' and job.terminal_reason=='AMBIGUOUS'


def test_link_challenge_consumption_is_persistent_across_independent_processes(telegram_graph):
    w,a,b=telegram_graph;token=start(w);env=environment(w)
    env['FICTIONAL_TELEGRAM_ACCOUNT']=str(w.users[0]);env['FICTIONAL_TELEGRAM_CHALLENGE']=token
    code=GUARD+"""
import os,json
from uuid import UUID
from backend.app.observations.config import operator_target,ROOT
from backend.app.telegram.proof import IsolatedTestUpdateSource
from backend.app.telegram.contracts import FictionalRecipient
source=IsolatedTestUpdateSource(operator_target('test',env_file=ROOT/'.env'))
proof=source.issue(account_id=UUID(os.environ['FICTIONAL_TELEGRAM_ACCOUNT']),
    challenge=os.environ['FICTIONAL_TELEGRAM_CHALLENGE'],recipient=FictionalRecipient('TEST_USER_1','TEST_CHAT_2'))
print(json.dumps({'result':source.consume(proof)}))
"""
    for expected in ('TEST_ONLY_LINKED','REJECTED'):
        child=subprocess.run([sys.executable,'-c',code],env=env,capture_output=True,text=True,timeout=25)
        assert child.returncode==0 and not child.stderr,'Fictional proof process failed; private output withheld.'
        assert json.loads(child.stdout)=={'result':expected} and token not in child.stdout
    assert len(rows(w,TelegramBinding))==1 and rows(w,TelegramLinkChallenge)[0].state=='CONSUMED'


def test_actual_http_link_status_consent_revoke_and_restart_have_no_verification_shortcut(telegram_graph):
    from backend.app.telegram.contracts import FictionalRecipient
    w,a,b=telegram_graph
    with local_server(w.databases.app_target.settings) as base:
        assert request(base,'/api/telegram/link/status')[0]==401
        assert request(base,'/api/telegram/link/start',method='POST',payload={},token='A'*43)[0]==401
        code,data,headers=request(base,'/api/telegram/link/start',method='POST',payload={},token=w.tokens[0])
        assert code==200 and headers['Cache-Control']=='no-store';token=data['challenge']
        assert data['status']=='AWAITING_TRUSTED_CONFIRMATION'
        assert request(base,'/api/telegram/link/confirm',method='POST',payload={'verified':True},token=w.tokens[0])[0]==404
        adapter=source(w)
        proof=adapter.issue(account_id=w.users[0],challenge=token,recipient=FictionalRecipient('TEST_USER_1','TEST_CHAT_2'))
        assert adapter.consume(proof)=='TEST_ONLY_LINKED'
        assert request(base,'/api/telegram/consent',method='POST',payload={'enabled':True},token=w.tokens[0])[1]['consented'] is True
    with local_server(w.databases.app_target.settings) as base:
        own=request(base,'/api/telegram/link/status',token=w.tokens[0])[1]
        other=request(base,'/api/telegram/link/status',token=w.tokens[1])[1]
        assert own['binding']=='TEST_ONLY' and own['consented'] is True and other['binding']=='NONE'
        assert not any(s in json.dumps(own) for s in (token,'TEST_CHAT_','TEST_USER_','digest'))
        assert request(base,'/api/telegram/link/revoke',method='POST',payload={},token=w.tokens[0])[0]==200
    with local_server(w.databases.app_target.settings) as base:
        assert request(base,'/api/telegram/link/status',token=w.tokens[0])[1]['binding']=='NONE'
        assert request(base,'/health')[1]=={'status':'ok','app':'StockTracker V2'}
