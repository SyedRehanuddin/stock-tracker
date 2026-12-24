"""Independent guarded operator processes, failures and killed read-only sessions."""
from concurrent.futures import ThreadPoolExecutor
import json,os,subprocess,sys,time
import pytest
from sqlalchemy import select,text
from backend.app.database.models import UserSubscription,StockCheckAttempt,NotificationOutbox
from backend.tests.integration.test_scheduler_postgresql import scheduled,observations,watch,rows
from backend.tests.integration.test_events_processes_http import environment
from backend.tests.integration.test_email_processes_http import GUARD

pytestmark=pytest.mark.db_integration


def command(action):
    return [sys.executable,'-c',GUARD+'\nfrom backend.app.operations.cli import main\nraise SystemExit(main())',action,'--target','test']


def invoke(w,action):
    child=subprocess.run(command(action),env=environment(w),capture_output=True,text=True,timeout=35)
    assert child.returncode==0 and not child.stderr,'Local operator failed; private process output withheld.'
    data=json.loads(child.stdout)
    assert data['external_delivery']==data['external_provider']=='DISABLED'
    output=json.dumps(data)
    assert all(token not in output and str(owner) not in output for token,owner in zip(w.tokens,w.users))
    return data['evidence']


@pytest.mark.parametrize('action',['database','scheduler','notifications','retention'])
def test_actual_cli_restarts_preserve_state_and_never_execute_work(scheduled,action):
    w,a,b=scheduled;before=[(r.id,r.next_check_at) for r in rows(w,UserSubscription)]
    for _ in range(2):
        result=invoke(w,action)
        if action in {'scheduler','notifications'}:assert result['worker_liveness']=='UNKNOWN'
    assert before==[(r.id,r.next_check_at) for r in rows(w,UserSubscription)]
    assert not rows(w,StockCheckAttempt) and not rows(w,NotificationOutbox)


def test_concurrent_inspection_processes_remain_read_only(scheduled):
    w,a,b=scheduled
    with ThreadPoolExecutor(max_workers=4) as pool:
        result=list(pool.map(lambda action:invoke(w,action),['database','scheduler','notifications','retention']))
    assert result[1]['due_subscriptions']==2 and result[1]['distinct_due_products']==1
    assert not rows(w,StockCheckAttempt) and not rows(w,NotificationOutbox)


def test_unavailable_postgresql_is_sanitized_and_next_process_recovers(databases):
    env=os.environ.copy();url=databases.app_target.settings.url.set(port=1)
    env['TEST_DATABASE_URL']=url.render_as_string(hide_password=False)
    child=subprocess.run(command('database'),env=env,capture_output=True,text=True,timeout=20)
    assert child.returncode==4 and not child.stderr
    result=json.loads(child.stdout)
    assert result['error']=='DATABASE_INSPECTION_UNAVAILABLE'
    private_value_absent=url.password not in child.stdout and '://' not in child.stdout
    assert private_value_absent, 'Private process output detected; details withheld.'
    env['TEST_DATABASE_URL']=databases.app_target.settings.url.render_as_string(hide_password=False)
    next_child=subprocess.run(command('database'),env=env,capture_output=True,text=True,timeout=25)
    assert next_child.returncode==0 and not next_child.stderr
    assert json.loads(next_child.stdout)['evidence']['read_only'] is True


def test_killed_readonly_process_releases_transaction_without_repair(databases,tmp_path):
    ready=tmp_path/'read-only-ready'
    code=GUARD+'''
from pathlib import Path
import os,time
from sqlalchemy import text
from backend.app.observations.config import operator_target
from backend.app.operations.diagnostics import readonly
with readonly(operator_target('test')) as session:
    assert session.scalar(text('SHOW transaction_read_only'))=='on'
    pid=session.scalar(text('SELECT pg_backend_pid()'))
    Path(os.environ['FICTIONAL_OPERATIONS_READY']).write_text(str(pid),encoding='utf-8')
    time.sleep(60)
'''
    env=os.environ.copy();env['TEST_DATABASE_URL']=databases.app_target.settings.url.render_as_string(hide_password=False)
    env['FICTIONAL_OPERATIONS_READY']=str(ready)
    child=subprocess.Popen([sys.executable,'-c',code],env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    try:
        deadline=time.monotonic()+10
        while not ready.exists() and child.poll() is None and time.monotonic()<deadline:time.sleep(.02)
        assert ready.exists(),'Read-only child failed; private output withheld.'
        pid=int(ready.read_text());child.kill();child.communicate(timeout=5)
    finally:
        if child.poll() is None:child.kill();child.communicate(timeout=5)
    with databases.application.connect() as c:
        deadline=time.monotonic()+5
        while c.scalar(text('SELECT EXISTS(SELECT 1 FROM pg_stat_activity WHERE pid=:pid AND xact_start IS NOT NULL)'),{'pid':pid}):
            assert time.monotonic()<deadline
            c.rollback();time.sleep(.02)
    healthy=subprocess.run(command('database'),env=env,capture_output=True,text=True,timeout=25)
    assert healthy.returncode==0 and not healthy.stderr
