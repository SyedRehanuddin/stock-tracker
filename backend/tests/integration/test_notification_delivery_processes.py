"""Independent local workers killed at each durable boundary; no outbound transport."""
import json,subprocess,sys,time
from datetime import timedelta
from concurrent.futures import ThreadPoolExecutor
from threading import Event
import pytest
from backend.app.database.models import NotificationDeliveryAttempt,EmailTestAttempt
from backend.tests.integration.test_telegram_postgresql import telegram_graph,email_graph,observations,watch,restock,rows,telegram_ready
from backend.tests.integration.test_events_processes_http import environment,competing
from backend.tests.integration.test_email_processes_http import GUARD
from backend.tests.integration.test_notification_delivery_postgresql import engine_service,clock_after_work
from backend.tests.integration.test_auth_http import local_server,request

pytestmark=pytest.mark.db_integration
ARGS=['run','--target','test','--mode','local-sink','--confirm-fictional-test-data']


def command(channel='EMAIL',prefix='',extra=()):
    return [sys.executable,'-u','-c',GUARD+'\n'+prefix+'\nfrom backend.app.notification_delivery.cli import main\nraise SystemExit(main())',*ARGS,'--channel',channel,*extra]


def invoke(w,channel='EMAIL'):
    child=subprocess.run(command(channel),env=environment(w),capture_output=True,text=True,timeout=25)
    assert child.returncode==0 and not child.stderr,'Isolated reliability worker failed; private output withheld.'
    result=json.loads(child.stdout)
    assert result['externally_delivered']==0
    return result


@pytest.mark.parametrize('boundary',['before_claim_commit','after_claim_commit','after_begin_commit','inside_sink',
    'after_sink_before_ack','during_ack_persistence','after_ack_commit'])
def test_process_kill_at_durable_boundaries_recovers_without_resending_uncertainty(email_graph,tmp_path,boundary):
    w,a,b=email_graph;restock(w);ready=tmp_path/'fictional-delivery-boundary'
    prefix="""
import os,time
from pathlib import Path
from sqlalchemy import event
from sqlalchemy.orm import Session
from backend.app.notification_delivery.service import LeaseService
from backend.app.email_delivery.transport import LocalEmailSink
from backend.app.email_delivery import processor

def pause():
    Path(os.environ['FICTIONAL_DELIVERY_READY']).write_text('flushed',encoding='utf-8')
    time.sleep(60)
boundary=os.environ['FICTIONAL_DELIVERY_BOUNDARY']
if boundary=='before_claim_commit':
    def flushed(session,context):
        if session.connection().info.get('notification_delivery_phase')=='claim':pause()
    event.listen(Session,'after_flush_postexec',flushed)
elif boundary in ('after_claim_commit','after_begin_commit','after_ack_commit'):
    name={'after_claim_commit':'claim','after_begin_commit':'begin','after_ack_commit':'acknowledge'}[boundary]
    original=getattr(LeaseService,name)
    def held(self,*args,**kwargs):
        result=original(self,*args,**kwargs);pause();return result
    setattr(LeaseService,name,held)
elif boundary in ('inside_sink','after_sink_before_ack'):
    original=LocalEmailSink.submit
    def held(self,*args,**kwargs):
        if boundary=='inside_sink':pause()
        result=original(self,*args,**kwargs)
        if boundary=='after_sink_before_ack':pause()
        return result
    LocalEmailSink.submit=held
else:
    original=processor.record_attempt
    def held(*args,**kwargs):
        result=original(*args,**kwargs);pause();return result
    processor.record_attempt=held
"""
    env=environment(w);env['FICTIONAL_DELIVERY_READY']=str(ready);env['FICTIONAL_DELIVERY_BOUNDARY']=boundary
    child=subprocess.Popen(command(prefix=prefix),env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    try:
        deadline=time.monotonic()+15
        while not ready.exists() and child.poll() is None and time.monotonic()<deadline:time.sleep(.02)
        assert ready.exists(),'Worker did not reach controlled boundary; private output withheld.'
        child.kill();child.communicate(timeout=5)
    finally:
        if child.poll() is None:child.kill();child.communicate(timeout=5)
    evidence=rows(w,NotificationDeliveryAttempt)
    assert len(evidence)==int(boundary=='after_ack_commit')
    now=clock_after_work(w)[0]+timedelta(seconds=31)
    result=engine_service(w,lambda:now).recover(limit=20)
    started=boundary in ('after_begin_commit','inside_sink','after_sink_before_ack','during_ack_persistence')
    expected_recovered=0 if boundary=='before_claim_commit' else (2 if boundary=='after_claim_commit' else 1)
    assert result=={'recovered':expected_recovered,'ambiguous':int(started),'canceled':0}
    assert invoke(w)['accepted']==(1 if started or boundary=='after_ack_commit' else 2)
    assert invoke(w)['attempted']==0
    saved=rows(w,NotificationDeliveryAttempt)
    assert len(saved)==len(rows(w,EmailTestAttempt))==2
    assert len({(r.outbox_id,r.attempt_number) for r in saved})==2
    assert sum(r.outcome=='TEST_AMBIGUOUS' for r in saved)==int(started)
    assert all(r.delivered_at is None for r in rows(w))


@pytest.mark.parametrize('channel',['EMAIL','TELEGRAM'])
def test_independent_reliability_workers_claim_once_and_restarts_are_idle(telegram_graph,channel):
    w,a,b=telegram_graph;telegram_ready(w);restock(w)
    result=competing(w,[command(channel,extra=['--limit','1'])]*4)
    expected=2 if channel=='EMAIL' else 1
    assert sum(r['accepted'] for r in result)==expected
    assert len([r for r in rows(w,NotificationDeliveryAttempt) if r.channel==channel])==expected
    assert invoke(w,channel)['attempted']==0


@pytest.mark.parametrize('channel',['EMAIL','TELEGRAM'])
def test_actual_http_revokes_while_sink_blocked_and_restart_preserves_cancellation(telegram_graph,monkeypatch,channel):
    from sqlalchemy import select
    from backend.app.database.models import User
    from backend.app.email_delivery.transport import LocalEmailSink
    from backend.app.telegram.transport import LocalTelegramSink
    from backend.tests.integration.test_email_postgresql import process
    from backend.tests.integration.test_telegram_postgresql import tg_process
    from backend.tests.integration.test_settings_notifications import ready
    w,a,b=telegram_graph;ready(w);restock(w)
    sink=LocalEmailSink() if channel=='EMAIL' else LocalTelegramSink();original=sink.submit
    reached=Event();release=Event()
    with w.databases.application.connect() as c:email=c.scalar(select(User.email).where(User.id==w.users[0]))
    def held(message):
        if channel=='TELEGRAM' or message.recipient==email:
            reached.set();assert release.wait(10)
        return original(message)
    monkeypatch.setattr(sink,'submit',held)
    with local_server(w.databases.app_target.settings) as base,ThreadPoolExecutor(max_workers=2) as pool:
        running=pool.submit(process,w,sink) if channel=='EMAIL' else pool.submit(tg_process,w,sink)
        try:
            assert reached.wait(5)
            patch=pool.submit(request,base,'/api/settings',method='PATCH',payload={'paused':True},token=w.tokens[0])
            code,data,headers=patch.result(5)
            assert code==200 and data['paused'] and headers['Cache-Control']=='no-store'
            assert request(base,'/api/notifications',token=w.tokens[0])[0]==200
            assert request(base,'/api/settings')[0]==401
            assert request(base,'/api/settings',method='PATCH',payload={'user_id':str(w.users[1])},token=w.tokens[0])[0]==422
            assert request(base,'/api/notifications/send',method='POST',payload={},token=w.tokens[0])[0]==404
        finally:release.set()
        running.result(15)
    with local_server(w.databases.app_target.settings) as base:
        assert request(base,'/api/settings',token=w.tokens[0])[1]['paused']
        assert not request(base,'/api/settings',token=w.tokens[1])[1]['paused']
        assert request(base,'/health')[0]==200
    own=next(r for r in rows(w) if r.recipient_id==w.users[0] and r.channel==channel)
    assert own.state=='CANCELED' and own.delivered_at is None
    assert next(r for r in rows(w,NotificationDeliveryAttempt) if r.outbox_id==own.id).outcome=='TEST_AUTHORIZATION_REVOKED'
