"""Operator entry point validates arguments and redacts private failures."""
import pytest


@pytest.mark.parametrize('args',[[],['--product-id','SIM-ORBIT-MOUSE'],
    ['--target','test'],['--target','test','--product-id','SIM-ORBIT-MOUSE','--count','0'],
    ['--target','test','--product-id','SIM-ORBIT-MOUSE','--count','11'],
    ['--target','test','--product-id','SIM-ORBIT-MOUSE','--count','FICTIONAL_PRIVATE']])
def test_invalid_cli_arguments_are_safe(args,capsys):
    from backend.app.observations.check import main
    with pytest.raises(SystemExit) as caught:main(args)
    assert caught.value.code==2 and 'FICTIONAL_PRIVATE' not in capsys.readouterr().err


def test_cli_configuration_failure_does_not_print_private_details(monkeypatch,capsys):
    from backend.app.observations import check
    def fail(*a,**kw):raise ValueError('FICTIONAL_PRIVATE_URL')
    monkeypatch.setattr(check,'operator_target',fail)
    assert check.main(['--target','test','--product-id','SIM-ORBIT-MOUSE'])==1
    output=capsys.readouterr()
    assert 'FICTIONAL_PRIVATE_URL' not in output.out+output.err and 'Traceback' not in output.err
