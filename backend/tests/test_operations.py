"""Operator contracts exercise outputs and rejected capabilities, never private settings."""
import importlib.util
import json
from dataclasses import replace
from pathlib import Path
import pytest
from sqlalchemy.engine import URL
from backend.app.database.config import DatabaseSettings
from backend.app.database.safety import Target


def modules():
    assert importlib.util.find_spec('backend.app.operations') is not None, 'Local operations interface is missing.'
    from backend.app.operations import cli, configuration, diagnostics
    return cli, configuration, diagnostics


def fictional_environment():
    result={}
    for key,database,role in [('DATABASE_URL','stocktracker_v2','stocktracker_app'),
        ('TEST_DATABASE_URL','stocktracker_v2_test','stocktracker_app'),
        ('MIGRATION_DATABASE_URL','stocktracker_v2','stocktracker_migrator'),
        ('TEST_MIGRATION_DATABASE_URL','stocktracker_v2_test','stocktracker_migrator')]:
        result[key]=URL.create('postgresql+psycopg',username=role,password='FICTIONAL_OPERATIONS_ONLY_42!',
            host='127.0.0.1',port=5432,database=database).render_as_string(hide_password=False)
    return result


@pytest.mark.parametrize('args',[
    [],['status'],['restore','--target','dev'],['status','--target','production'],
    ['status','--target','test','--url','FICTIONAL_PRIVATE_INPUT'],
    ['status','--target','test','--name','unused'],
    ['scheduler','--target','test','--role','migration'],
    ['retention','--target','test','--retention-days','0'],
    ['retention','--target','test','--retention-days','3651'],
    ['retention','--target','test','--retention-days','FICTIONAL_PRIVATE_INPUT'],
    ['status','--target','test','--confirm-empty-test-backup'],
    ['status','--target','test','--restore-target','stocktracker_v2'],
])
def test_invalid_cli_arguments_fail_closed_without_echoing(args,capsys):
    cli,_,_=modules()
    assert cli.main(args)==2
    output=capsys.readouterr()
    data=json.loads(output.out)
    assert data['classification']=='BLOCKED' and data['error']=='INVALID_ARGUMENTS'
    assert output.err=='' and 'FICTIONAL_PRIVATE_INPUT' not in output.out


def test_configuration_validates_all_four_separate_connections_without_echo(monkeypatch):
    _,config,_=modules();env=fictional_environment()
    monkeypatch.setattr(config,'dependency_consistent',lambda:True)
    result=config.inspect_configuration(environ=env,env_file=None)
    assert result['classification']=='READY_FOR_LOCAL_TESTING'
    assert result['external_provider']=='DISABLED' and result['external_delivery']=='DISABLED'
    assert result['database_settings']=={'application_dev':True,'application_test':True,'migration_dev':True,'migration_test':True}
    assert 'FICTIONAL_OPERATIONS_ONLY' not in json.dumps(result)
    assert all(value not in json.dumps(result) for value in env.values())


@pytest.mark.parametrize('key',list(fictional_environment()))
def test_missing_named_setting_never_falls_back_to_another_connection(key,monkeypatch):
    _,config,_=modules();env=fictional_environment();del env[key]
    monkeypatch.setattr(config,'dependency_consistent',lambda:True)
    assert config.inspect_configuration(environ=env,env_file=None)['classification']=='NOT_CONFIGURED'


@pytest.mark.parametrize('change',['remote','wrong_database','superuser','same_database','different_server','different_port'])
def test_configuration_rejects_wrong_or_inconsistent_target_identity(change,monkeypatch):
    _,config,_=modules();env=fictional_environment()
    url=DatabaseSettings.from_url(env['TEST_DATABASE_URL']).url
    kwargs={'remote':{'host':'example.invalid'},'wrong_database':{'database':'unrelated'},
        'superuser':{'username':'postgres'},'same_database':{'database':'stocktracker_v2'},
        'different_server':{'host':'::1'},'different_port':{'port':5433}}[change]
    env['TEST_DATABASE_URL']=url.set(**kwargs).render_as_string(hide_password=False)
    monkeypatch.setattr(config,'dependency_consistent',lambda:True)
    assert config.inspect_configuration(environ=env,env_file=None)['classification']=='BLOCKED'


@pytest.mark.parametrize('key,value',[('AUTH_SESSION_SECONDS','59'),('AUTH_SESSION_SECONDS','86401'),
    ('WATCHLIST_MAX_ITEMS','0'),('WATCHLIST_MAX_ITEMS','101'),('SMTP_HOST','example.invalid'),
    ('TELEGRAM_BOT_TOKEN','FICTIONAL_PRIVATE_INPUT'),('AMAZON_PROVIDER_ENABLED','true')])
def test_unsafe_configuration_is_blocked_without_exposing_values(key,value,monkeypatch):
    _,config,_=modules();env=fictional_environment();env[key]=value
    monkeypatch.setattr(config,'dependency_consistent',lambda:True)
    result=config.inspect_configuration(environ=env,env_file=None)
    assert result['classification']=='BLOCKED'
    assert 'FICTIONAL_PRIVATE_INPUT' not in json.dumps(result)


def test_dependency_failure_is_reported_without_pip_output(monkeypatch):
    _,config,_=modules()
    monkeypatch.setattr(config,'dependency_consistent',lambda:False)
    result=config.inspect_configuration(environ=fictional_environment(),env_file=None)
    assert result['classification']=='BLOCKED' and result['dependency_consistency'] is False


def test_cli_sanitizes_unexpected_exceptions_and_never_claims_rollback(monkeypatch,capsys):
    cli,_,diag=modules()
    def fail(*args,**kwargs):raise RuntimeError('FICTIONAL_PRIVATE_INPUT')
    monkeypatch.setattr(cli,'operator_target',fail)
    assert cli.main(['status','--target','test'])==3
    text=capsys.readouterr().out;data=json.loads(text)
    assert 'FICTIONAL_PRIVATE_INPUT' not in text and 'rollback' not in text.lower()
    assert data['classification']=='BLOCKED' and data['error']=='CONFIGURATION_REJECTED'


def test_no_http_operations_and_only_explicit_browser_authentication():
    modules()
    from backend.app.main import create_app
    app=create_app();schema=app.openapi()
    assert sum(len(methods) for methods in schema['paths'].values())==66
    assert set(schema['paths']['/api/watchlist/amazon'])=={'post'}
    assert {path for path in schema['paths'] if '/browser/' in path} == {'/api/browser/auth/' + action for action in ('csrf', 'register', 'login', 'logout', 'verification', 'verification/request', 'verification/confirm', 'recovery/request', 'recovery/reset', 'password/forgot', 'password/reset', 'email/confirm', 'email/stop')}
    assert not any('/operations' in path or '/backup' in path for path in schema['paths'])


@pytest.mark.parametrize('target_name',['stocktracker_v2','stocktracker_v2_test','arbitrary_scratch'])
def test_restore_execution_is_unavailable_even_for_named_scratch(target_name,capsys):
    cli,_,_=modules()
    assert cli.main(['recovery-plan','--target','test','--restore-target',target_name])==7
    data=json.loads(capsys.readouterr().out)
    assert data['classification']=='BLOCKED' and data['error']=='RESTORE_EXECUTION_UNAVAILABLE'


@pytest.mark.parametrize('action',['backup','verify-backup'])
def test_test_backup_artifacts_cannot_be_selected_as_development_target(action,capsys):
    cli,_,_=modules()
    assert cli.main([action,'--target','dev','--name','nonexistent'])==6
    assert json.loads(capsys.readouterr().out)['error']=='BACKUP_TARGET_REJECTED'


@pytest.mark.parametrize('key',['PGHOSTADDR','PGHOST','PGPORT','PGSERVICE','PGSERVICEFILE','PGSYSCONFDIR'])
def test_inherited_libpq_routing_configuration_is_blocked_without_echo(key,monkeypatch):
    _,config,_=modules();env=fictional_environment();env[key]='FICTIONAL_OVERRIDE_DO_NOT_PRINT'
    monkeypatch.setattr(config,'dependency_consistent',lambda:True)
    result=config.inspect_configuration(environ=env,env_file=None)
    assert result['classification']=='BLOCKED'
    assert result['libpq_routing_overrides_absent'] is False
    assert 'FICTIONAL_OVERRIDE_DO_NOT_PRINT' not in json.dumps(result)


@pytest.mark.parametrize('key',['PGHOSTADDR','PGHOST','PGPORT','PGSERVICE','PGSERVICEFILE','PGSYSCONFDIR'])
def test_inherited_libpq_routing_is_rejected_before_any_engine_construction(key,monkeypatch):
    _,_,diag=modules()
    settings=DatabaseSettings.from_url(fictional_environment()['TEST_DATABASE_URL'])
    target=Target(settings,'stocktracker_v2_test','stocktracker_app','test','application')
    called=[]
    def forbidden(_):called.append(True);raise AssertionError('No connection is permitted.')
    monkeypatch.setattr(diag,'build_engine',forbidden)
    monkeypatch.setenv(key,'FICTIONAL_OVERRIDE_DO_NOT_PRINT')
    with pytest.raises(diag.OperationFailure) as caught:
        with diag.readonly(target):pass
    assert not called, 'Inherited libpq routing reached engine construction.'
    assert caught.value.error=='CONNECTION_ENVIRONMENT_REJECTED'


def test_operator_keyboard_interrupt_is_structured_and_does_not_claim_rollback(monkeypatch,capsys):
    cli,_,_=modules()
    def interrupt(*args,**kwargs):raise KeyboardInterrupt()
    monkeypatch.setattr(cli,'operator_target',interrupt)
    try:code=cli.main(['database','--target','test'])
    except KeyboardInterrupt:pytest.fail('Normal operator interruption escaped the structured boundary.',pytrace=False)
    assert code==130
    output=capsys.readouterr()
    assert output.err=='' and 'rollback' not in output.out.lower()
    assert json.loads(output.out)['error']=='INTERRUPTED_NOT_CONFIRMED'


def test_offline_archive_verification_does_not_load_database_credentials(monkeypatch,capsys):
    cli,_,_=modules()
    from backend.app.operations import backup
    def forbidden(*args,**kwargs):raise AssertionError('Offline verification must not load private connection settings.')
    monkeypatch.setattr(cli,'operator_target',forbidden)
    monkeypatch.setattr(backup,'verify_backup',lambda name:{'integrity':'HASH_MATCH','restore_executed':False})
    assert cli.main(['verify-backup','--target','test','--name','fixture'])==0
    assert json.loads(capsys.readouterr().out)['evidence']['integrity']=='HASH_MATCH'
