"""Actual event HTTP/server restarts, process concurrency and atomic crash rollback."""
import json,os,subprocess,sys,time
from pathlib import Path
import pytest
from backend.tests.integration.test_events_postgresql import observations,watch,rows,three
from backend.tests.integration.test_auth_http import local_server,request
from backend.tests.integration.test_observation_http import operator
from backend.app.database.models import StockCheckAttempt,StockEvent,NotificationOutbox

pytestmark=pytest.mark.db_integration


def environment(w):
    result=os.environ.copy()
    result['TEST_DATABASE_URL']=w.databases.app_target.settings.url.render_as_string(hide_password=False)
    return result


def manual():return [sys.executable,'-m','backend.app.observations.check','--target','test','--product-id','SIM-ORBIT-MOUSE']
def worker():return [sys.executable,'-m','backend.app.scheduler.worker','--target','test','--once']


def competing(w,commands):
    processes=[subprocess.Popen(command,env=environment(w),stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True) for command in commands]
    outputs=[]
    try:
        for process in processes:
            output,error=process.communicate(timeout=35)
            assert process.returncode==0,'Fictional worker/operator failed; private output withheld.'
            assert not error
            outputs.append(json.loads(output))
    finally:
        for process in processes:
            if process.poll() is None:process.kill();process.communicate(timeout=5)
    return outputs


def test_concurrent_operator_processes_create_one_restock_for_one_trigger(observations):
    w,a,b=observations;competing(w,[manual(),manual(),manual()])
    assert sorted(r.mock_sequence for r in rows(w,StockCheckAttempt))==[1,2,3]
    assert len(rows(w,StockEvent))==1 and rows(w,StockEvent)[0].triggering_sequence==3
    assert len(rows(w,NotificationOutbox))==2


def test_competing_scheduler_workers_commit_one_restock_with_due_progress(observations):
    w,a,b=observations;operator(w,2)
    results=competing(w,[worker(),worker(),worker(),worker()])
    assert sum(r['persisted_checks'] for r in results)==1
    assert len(rows(w,StockCheckAttempt))==3 and len(rows(w,StockEvent))==1
    assert len(rows(w,NotificationOutbox))==2


def test_actual_manual_and_scheduler_process_overlap_preserves_event_identity(observations):
    w,a,b=observations;operator(w,1)
    competing(w,[manual(),worker()])
    assert sorted(r.mock_sequence for r in rows(w,StockCheckAttempt))==[1,2,3]
    assert len(rows(w,StockEvent))==1
    event=rows(w,StockEvent)[0]
    trigger=next(row for row in rows(w,StockCheckAttempt) if row.id==event.triggering_observation_id)
    assert trigger.mock_sequence==3


def test_killed_process_rolls_back_flushed_event_and_attempt_then_recovers(observations,tmp_path):
    w,a,b=observations;operator(w,2);ready=tmp_path/'event-flushed'
    code="""
import os,time
from pathlib import Path
from backend.app.observations.execution import MockCheckExecutor
from backend.app.observations.check import main
original=MockCheckExecutor.check_in_session
def paused(*args,**kwargs):
    result=original(*args,**kwargs)
    Path(os.environ['FICTIONAL_EVENT_READY']).write_text('flushed')
    time.sleep(60)
    return result
MockCheckExecutor.check_in_session=paused
raise SystemExit(main(['--target','test','--product-id','SIM-ORBIT-MOUSE']))
"""
    env=environment(w);env['FICTIONAL_EVENT_READY']=str(ready)
    process=subprocess.Popen([sys.executable,'-u','-c',code],env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    try:
        deadline=time.monotonic()+15
        while not ready.exists() and process.poll() is None and time.monotonic()<deadline:time.sleep(.02)
        assert ready.exists(),'Child did not reach event persistence; private output withheld.'
        process.kill();process.communicate(timeout=5)
    finally:
        if process.poll() is None:process.kill();process.communicate(timeout=5)
    assert len(rows(w,StockCheckAttempt))==2 and not rows(w,StockEvent)
    operator(w,1)
    assert len(rows(w,StockCheckAttempt))==3 and len(rows(w,StockEvent))==1


def test_real_http_shared_event_history_survives_server_restart_without_delivery(observations):
    w,a,b=observations
    own='/api/watchlist/'+a['subscription_id']+'/events'
    other='/api/watchlist/'+b['subscription_id']+'/events'
    with local_server(w.databases.app_target.settings) as base:
        assert request(base,own,token=w.tokens[0])[1]=={'items':[],'next_cursor':None}
        assert request(base,own)[0]==401
        assert request(base,own,token='A'*43)[0]==401
        operator(w,3)
        status,data,headers=request(base,own,token=w.tokens[0])
        assert status==200 and headers['Cache-Control']=='no-store'
        assert len(data['items'])==1 and data['items'][0]['event_type']=='RESTOCK' and data['items'][0]['simulated'] is True
        assert data==request(base,other,token=w.tokens[1])[1]
        assert request(base,other,token=w.tokens[0])[0]==404
        assert request(base,own,method='POST',token=w.tokens[0])[0]==405
        event_id=data['items'][0]['id']
    with local_server(w.databases.app_target.settings) as base:
        saved=request(base,own,token=w.tokens[0])[1]
        assert saved['items'][0]['id']==event_id
        operator(w,1) # Final AVAILABLE repeats; there must still be only one restock.
        assert request(base,own,token=w.tokens[0])[1]==saved
        assert request(base,'/api/auth/logout',method='POST',token=w.tokens[0])[0]==204
        assert request(base,own,token=w.tokens[0])[0]==401
        assert request(base,other,token=w.tokens[1])[0]==200
    assert len(rows(w,StockCheckAttempt))==4 and len(rows(w,StockEvent))==1
    assert len(rows(w,NotificationOutbox))==2
