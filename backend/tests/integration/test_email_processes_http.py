"""Real isolated subprocess, crash recovery and HTTP; no outbound email capability."""
import json,os,subprocess,sys,time
import pytest
from sqlalchemy import update,func
from backend.app.database.models import NotificationOutbox,EmailTestAttempt
from backend.tests.integration.test_email_postgresql import email_graph,observations,watch,rows,restock
from backend.tests.integration.test_events_processes_http import environment,competing
from backend.tests.integration.test_auth_http import local_server,request

pytestmark=pytest.mark.db_integration
ARGS=['--target','test','--mode','local-sink','--confirm-fictional-test-data']
GUARD="""
import socket,smtplib,urllib.request,http.client
def denied(*args,**kwargs):raise AssertionError('Forbidden outbound email I/O')
socket.getaddrinfo=denied
socket.create_connection=denied
socket.socket.connect=denied
smtplib.SMTP=denied
smtplib.SMTP_SSL=denied
urllib.request.urlopen=denied
http.client.HTTPConnection.connect=denied
"""


def command(extra=()):
    return [sys.executable,'-c',GUARD+'\nfrom backend.app.email_delivery.cli import main\nraise SystemExit(main())',*ARGS,*extra]


def invoke(w,extra=()):
    child=subprocess.run(command(extra),env=environment(w),capture_output=True,text=True,timeout=25)
    assert child.returncode==0,'Local sink process failed; private output withheld.'
    assert not child.stderr
    result=json.loads(child.stdout)
    assert result['mode']=='LOCAL_TEST_SINK' and result['externally_delivered']==0
    return result


def test_independent_local_sink_processes_do_not_duplicate_attempts_and_restart_is_idle(email_graph):
    w,a,b=email_graph;restock(w)
    results=competing(w,[command()]*3)
    assert sum(r['accepted'] for r in results)==2
    assert all(r['externally_delivered']==0 for r in results)
    assert len(rows(w,EmailTestAttempt))==2 and invoke(w)['attempted']==0


def test_retry_evidence_survives_process_restart_without_external_delivery(email_graph):
    w,a,b=email_graph;restock(w)
    assert invoke(w,['--outcome','RETRYABLE_FAILURE'])['retried']==2
    with w.databases.application.begin() as c:
        c.execute(update(NotificationOutbox).where(NotificationOutbox.channel=='EMAIL',
            NotificationOutbox.recipient_id.in_(w.users)).values(available_at=func.clock_timestamp()))
    assert invoke(w)['accepted']==2 and invoke(w)['attempted']==0
    assert len(rows(w,EmailTestAttempt))==4
    assert all(r.state=='TEST_ACCEPTED' and r.attempt_count==2 and r.delivered_at is None for r in rows(w) if r.channel=='EMAIL')


def test_process_kill_after_attempt_flush_rolls_back_then_new_process_recovers(email_graph,tmp_path):
    w,a,b=email_graph;restock(w);ready=tmp_path/'fictional-email-attempt-flushed'
    code=GUARD+"""
import os,time
from pathlib import Path
from backend.app.email_delivery import processor
from backend.app.email_delivery.cli import main
original=processor.record_attempt
def paused(*args,**kwargs):
    result=original(*args,**kwargs)
    Path(os.environ['FICTIONAL_EMAIL_READY']).write_text('flushed')
    time.sleep(60)
    return result
processor.record_attempt=paused
raise SystemExit(main())
"""
    env=environment(w);env['FICTIONAL_EMAIL_READY']=str(ready)
    child=subprocess.Popen([sys.executable,'-u','-c',code,*ARGS],env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    try:
        deadline=time.monotonic()+15
        while not ready.exists() and child.poll() is None and time.monotonic()<deadline:time.sleep(.02)
        assert ready.exists(),'Child did not reach test attempt persistence; private output withheld.'
        child.kill();child.communicate(timeout=5)
    finally:
        if child.poll() is None:child.kill();child.communicate(timeout=5)
    assert not rows(w,EmailTestAttempt)
    assert sum(r.dispatch_started_at is not None and r.attempt_count==1 for r in rows(w))==1
    from datetime import timedelta
    from backend.tests.integration.test_notification_delivery_postgresql import engine_service,clock_after_work
    now=clock_after_work(w)[0]+timedelta(seconds=31)
    assert engine_service(w,lambda:now).recover()=={'recovered':1,'ambiguous':1,'canceled':0}
    assert invoke(w)['accepted']==1 and len(rows(w,EmailTestAttempt))==2
    assert {r.outcome for r in rows(w,EmailTestAttempt)}=={'TEST_AMBIGUOUS','TEST_ACCEPTED'}


def test_actual_http_internal_owner_history_is_independent_of_email_tests(email_graph):
    w,a,b=email_graph;restock(w);assert invoke(w)['accepted']==2
    with local_server(w.databases.app_target.settings) as base:
        own=request(base,'/api/notifications',token=w.tokens[0])
        other=request(base,'/api/notifications',token=w.tokens[1])
        assert len(own[1]['items'])==len(other[1]['items'])==1
        assert own[1]['items'][0]['channel']=='INTERNAL' and own[1]['items'][0]['state']=='PENDING'
        assert own[1]['items'][0]['id']!=other[1]['items'][0]['id']
        assert '@' not in json.dumps(own[1]) and request(base,'/api/notifications')[0]==401
        assert request(base,'/api/auth/verify-email',method='POST',payload={'verified':True},token=w.tokens[0])[0]==404
        assert request(base,'/api/watchlist/'+a['subscription_id'],method='DELETE',token=w.tokens[0])[0]==204
    assert len(rows(w,EmailTestAttempt))==2 and all(r.delivered_at is None for r in rows(w))
