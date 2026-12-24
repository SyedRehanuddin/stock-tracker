"""Worker controls are explicit, bounded and safe to log."""
import pytest


@pytest.mark.parametrize('args',[[],['--target','dev'],['--once'],['--target','dev','--once','--loop'],
    ['--target','dev','--once','--batch-size','0'],['--target','dev','--once','--batch-size','101'],
    ['--target','dev','--loop','--poll-seconds','0'],['--target','dev','--loop','--poll-seconds','3601'],
    ['--target','prod','--once'],['--target','test','--once','--batch-size','FICTIONAL_PRIVATE']])
def test_invalid_worker_arguments_are_safe(args,capsys):
    from backend.app.scheduler.worker import main
    with pytest.raises(SystemExit) as caught:main(args)
    assert caught.value.code==2
    assert 'FICTIONAL_PRIVATE' not in capsys.readouterr().err


def test_worker_fatal_setup_is_static_json(monkeypatch,capsys):
    import json
    from backend.app.scheduler import worker
    def fail(*a,**kw):raise ValueError('FICTIONAL_PRIVATE_URL')
    monkeypatch.setattr(worker,'operator_target',fail)
    assert worker.main(['--target','test','--once'])==1
    output=capsys.readouterr()
    assert 'FICTIONAL_PRIVATE_URL' not in output.out+output.err
    assert json.loads(output.out)['status']=='fatal'


def test_scheduler_supports_caller_owned_day8_execution_without_private_provider_copy():
    from backend.app.observations.execution import MockCheckExecutor
    assert callable(getattr(MockCheckExecutor,'check_in_session',None))


def test_loop_survives_item_and_fatal_failures_with_bounded_backoff_and_safe_stop():
    import json
    from backend.app.scheduler.worker import run_cycles
    from backend.app.scheduler.service import CycleResult
    attempts=[];sleeps=[];output=[]
    def cycle():
        attempts.append(1)
        if len(attempts)<=3:raise RuntimeError('FICTIONAL_RAW_DB_SECRET')
        return CycleResult('2026-10-17T00:00:00+00:00',status='partial',failures=1)
    def sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps)==4:raise KeyboardInterrupt
    assert run_cycles(cycle,loop=True,poll_seconds=5,emit=output.append,sleep=sleep)==0
    assert sleeps==[5,10,20,5]
    assert [json.loads(line)['status'] for line in output]==['fatal','fatal','fatal','partial','stopped']
    assert 'FICTIONAL_RAW_DB_SECRET' not in str(output)


@pytest.mark.parametrize('status,code',[('complete',0),('idle',0),('busy',0),('deferred',0),('partial',3)])
def test_once_exit_code_matches_committed_summary(status,code):
    from backend.app.scheduler.worker import run_cycles
    from backend.app.scheduler.service import CycleResult
    output=[]
    assert run_cycles(lambda:CycleResult('2026-10-17T00:00:00+00:00',status=status),emit=output.append)==code
    assert len(output)==1
