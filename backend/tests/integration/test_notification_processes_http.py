"""Actual local HTTP, independent checks/workers and killed partial fan-out."""
import os,subprocess,sys,time
import pytest
from backend.tests.integration.test_notifications_postgresql import observations,watch,rows,run,three
from backend.tests.integration.test_events_processes_http import competing,manual,worker,environment
from backend.tests.integration.test_auth_http import local_server,request
from backend.tests.integration.test_observation_http import operator
from backend.app.database.models import StockCheckAttempt,StockEvent,NotificationOutbox

pytestmark=pytest.mark.db_integration


@pytest.mark.parametrize('mode',['manual','workers','overlap'])
def test_competing_processes_have_one_pending_record_per_original_recipient(observations,mode):
    w,a,b=observations
    if mode=='manual':commands=[manual(),manual(),manual()]
    elif mode=='workers':operator(w,2);commands=[worker()]*4
    else:operator(w,1);commands=[manual(),worker()]
    competing(w,commands)
    assert len(rows(w,StockCheckAttempt))==3 and len(rows(w,StockEvent))==1
    work=rows(w,NotificationOutbox)
    assert len(work)==2 and {r.recipient_id for r in work}==set(w.users)
    assert all(r.state=='PENDING' and r.channel=='INTERNAL' and r.attempt_count==0 for r in work)


def test_process_killed_after_first_recipient_rolls_back_entire_fanout(observations,tmp_path):
    w,a,b=observations;operator(w,2);ready=tmp_path/'recipient-flushed'
    code="""
import os,time
from pathlib import Path
from backend.app.notifications import storage
from backend.app.observations.check import main
original=storage.insert_recipient
def paused(*args,**kwargs):
    result=original(*args,**kwargs)
    Path(os.environ['FICTIONAL_RECIPIENT_READY']).write_text('flushed')
    time.sleep(60)
    return result
storage.insert_recipient=paused
raise SystemExit(main(['--target','test','--product-id','SIM-ORBIT-MOUSE']))
"""
    env=environment(w);env['FICTIONAL_RECIPIENT_READY']=str(ready)
    child=subprocess.Popen([sys.executable,'-u','-c',code],env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    try:
        deadline=time.monotonic()+15
        while not ready.exists() and child.poll() is None and time.monotonic()<deadline:time.sleep(.02)
        assert ready.exists(),'Child did not reach partial fan-out; private output withheld.'
        child.kill();child.communicate(timeout=5)
    finally:
        if child.poll() is None:child.kill();child.communicate(timeout=5)
    assert len(rows(w,StockCheckAttempt))==2 and not rows(w,StockEvent) and not rows(w,NotificationOutbox)
    operator(w,1)
    assert len(rows(w,StockEvent))==1 and len(rows(w,NotificationOutbox))==2


def test_actual_http_owner_history_restart_unsubscribe_and_revocation(observations):
    w,a,b=observations
    with local_server(w.databases.app_target.settings) as base:
        assert request(base,'/api/notifications',token=w.tokens[0])[1]=={'items':[]}
        assert request(base,'/api/notifications')[0]==401
        assert request(base,'/api/notifications',token='A'*43)[0]==401
        operator(w,3)
        code,first,headers=request(base,'/api/notifications',token=w.tokens[0])
        other=request(base,'/api/notifications',token=w.tokens[1])[1]
        assert code==200 and headers['Cache-Control']=='no-store' and len(first['items'])==1
        assert first['items'][0]['id']!=other['items'][0]['id']
        assert first['items'][0]['event_id']==other['items'][0]['event_id']
        assert first['items'][0]['state']=='PENDING' and first['items'][0]['channel']=='INTERNAL'
        assert request(base,'/api/notifications',method='POST',token=w.tokens[0])[0]==405
    with local_server(w.databases.app_target.settings) as base:
        assert request(base,'/api/notifications',token=w.tokens[0])[1]==first
        assert request(base,'/api/watchlist/'+a['subscription_id'],method='DELETE',token=w.tokens[0])[0]==204
        canceled=request(base,'/api/notifications',token=w.tokens[0])[1]['items'][0]
        assert canceled['state']=='CANCELED' and canceled['eligible_now'] is False
        assert request(base,'/api/notifications',token=w.tokens[1])[1]==other
        assert request(base,'/api/auth/logout',method='POST',token=w.tokens[0])[0]==204
        assert request(base,'/api/notifications',token=w.tokens[0])[0]==401
    assert all(r.delivered_at is None and r.attempt_count==0 for r in rows(w,NotificationOutbox))
