"""Actual worker processes, abrupt rollback/recovery and idle polling resources."""
import json,os,subprocess,sys,time
from pathlib import Path
from datetime import timedelta
import pytest
from sqlalchemy import update
from backend.tests.integration.test_scheduler_postgresql import scheduled,observations,watch,rows,PAST
from backend.app.database.models import User,UserSubscription,StockCheckAttempt,NotificationOutbox

pytestmark=pytest.mark.db_integration


def environment(w):
    value=os.environ.copy()
    value['TEST_DATABASE_URL']=w.databases.app_target.settings.url.render_as_string(hide_password=False)
    return value


def arguments(*extra):return [sys.executable,'-u','-m','backend.app.scheduler.worker','--target','test',*extra]


def once(w):
    result=subprocess.run(arguments('--once'),env=environment(w),capture_output=True,text=True,timeout=25)
    assert result.returncode==0,'Worker failed; private process output withheld.'
    assert not result.stderr
    return json.loads(result.stdout)


def test_fresh_worker_processes_keep_due_times_and_mock_progress(scheduled):
    w,a,b=scheduled
    assert once(w)['persisted_checks']==1
    assert once(w)['status']=='idle'
    with w.databases.application.begin() as c:c.execute(update(UserSubscription).values(next_check_at=PAST))
    assert once(w)['persisted_checks']==1
    assert sorted(r.mock_sequence for r in rows(w,StockCheckAttempt))==[1,2]
    latest=w.call('get','/api/watchlist/'+a['subscription_id']+'/latest-check')
    assert latest.status_code==200 and latest.json()['check']['sequence']==2
    assert not rows(w,NotificationOutbox)


def test_simultaneous_workers_do_not_duplicate_shared_due_product(scheduled):
    w,a,b=scheduled
    processes=[subprocess.Popen(arguments('--once'),env=environment(w),stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True) for _ in range(4)]
    results=[]
    try:
        for process in processes:
            output,error=process.communicate(timeout=25)
            assert process.returncode==0,'Concurrent worker failed; private output withheld.'
            assert not error
            results.append(json.loads(output))
    finally:
        for process in processes:
            if process.poll() is None:process.kill();process.wait(timeout=5)
    assert sum(r['persisted_checks'] for r in results)==1
    assert len(rows(w,StockCheckAttempt))==1


def test_killed_worker_rolls_back_flushed_observation_and_releases_work(scheduled,tmp_path):
    w,a,b=scheduled;ready=tmp_path/'flushed-ready'
    code="""
import os,time
from pathlib import Path
from backend.app.observations.execution import MockCheckExecutor
from backend.app.scheduler.worker import main
original=MockCheckExecutor.check_in_session
def paused(*args,**kwargs):
    result=original(*args,**kwargs)
    Path(os.environ['FICTIONAL_TEST_READY_PATH']).write_text('flushed')
    time.sleep(60)
    return result
MockCheckExecutor.check_in_session=paused
raise SystemExit(main(['--target','test','--once']))
"""
    env=environment(w);env['FICTIONAL_TEST_READY_PATH']=str(ready)
    process=subprocess.Popen([sys.executable,'-u','-c',code],env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    try:
        deadline=time.monotonic()+15
        while not ready.exists() and process.poll() is None and time.monotonic()<deadline:time.sleep(.02)
        assert ready.exists(),'Worker did not reach uncommitted observation; private output withheld.'
        process.kill();process.communicate(timeout=5)
    finally:
        if process.poll() is None:process.kill();process.communicate(timeout=5)
    assert not rows(w,StockCheckAttempt)
    assert all(s.next_check_at==PAST for s in rows(w,UserSubscription))
    assert all(u.scheduler_turn==0 for u in rows(w,User))
    assert once(w)['persisted_checks']==1
    assert rows(w,StockCheckAttempt)[0].mock_sequence==1


def test_loop_releases_transaction_before_idle_sleep(scheduled):
    w,a,b=scheduled
    process=subprocess.Popen(arguments('--loop','--poll-seconds','5'),env=environment(w),stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    from concurrent.futures import ThreadPoolExecutor
    try:
        with ThreadPoolExecutor(max_workers=1) as reader:
            line=reader.submit(process.stdout.readline).result(timeout=15)
        summary=json.loads(line)
        assert summary['persisted_checks']==1
        # A separate process sees committed progress and can take the cycle mutex during polling sleep.
        assert once(w)['status']=='idle'
        assert len(rows(w,StockCheckAttempt))==1
    finally:
        if process.poll() is None:process.kill()
        process.communicate(timeout=5)
