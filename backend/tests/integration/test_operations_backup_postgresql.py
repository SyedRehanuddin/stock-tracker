"""Actual PostgreSQL 18 custom archives from the guarded empty test snapshot."""
from dataclasses import replace
import json
import subprocess
from uuid import uuid4
import pytest
from sqlalchemy import text
from backend.tests.integration.test_watchlist_postgresql import watch

pytestmark=pytest.mark.db_integration


def name(prefix='drill'):
    return prefix+'-'+uuid4().hex


def test_real_empty_test_dump_has_migration_data_and_full_offline_readability(databases,monkeypatch,capsys):
    from backend.app.operations import backup
    label=name();result=backup.create_backup(databases.app_target,label,confirm=True)
    assert result['backup_produced'] is True and result['integrity']=='HASH_MATCH'
    assert result['archive_readability']=='OFFLINE_FULL_READ_PASSED'
    assert result['actual_restore']=='ACTUAL_RESTORE_NOT_TESTED' and result['restore_executed'] is False
    assert result['schema_tables']==result['table_data_entries']==41
    assert result['key_constraint_entries']==88  # includes Alembic PK in addition to 87 application keys
    assert result['foreign_key_entries']==58 and result['explicit_index_entries']==35
    assert result['tools']=={'pg_dump':'18.6','pg_restore':'18.6'}
    folder=backup.safe_destination(label,must_exist=True)
    assert {p.name for p in folder.iterdir()}=={'archive.dump','manifest.json'}
    manifest=json.loads((folder/'manifest.json').read_text())
    assert manifest['business_rows']==0 and manifest['revision']=='20261225_0036'
    private_value_absent=databases.app_target.settings.url.password not in json.dumps(manifest)
    assert private_value_absent, 'Private connection material found; details withheld.'
    from backend.app.operations.cli import main
    monkeypatch.setenv('TEST_DATABASE_URL','')
    assert main(['verify-backup','--target','test','--name',label])==0
    assert json.loads(capsys.readouterr().out)['evidence']['sha256']==result['sha256']
    assert subprocess.run(['git','check-ignore','--quiet','--',str(folder)],capture_output=True).returncode==0
    with databases.application.connect() as c:
        for table in backup.migrations.TABLES:
            assert c.scalar(text('SELECT count(*) FROM stocktracker.'+table))==0


def test_real_archive_toc_rejects_missing_keys_foreign_keys_indexes_and_foreign_schema(databases):
    from backend.app.operations import backup
    label=name();backup.create_backup(databases.app_target,label,confirm=True)
    toc=backup.run_tool('pg_restore',['--list',str(backup.ARTIFACT_ROOT/label/'archive.dump')])
    lines=toc.decode('utf-8').splitlines()
    for kind in (' CONSTRAINT stocktracker ',' FK CONSTRAINT stocktracker ',' INDEX stocktracker '):
        removed=False;changed=[]
        for line in lines:
            if kind in line and not removed:removed=True;continue
            changed.append(line)
        assert removed
        with pytest.raises(backup.OperationFailure):backup.validate_toc('\n'.join(changed).encode())
    changed=toc.replace(b' INDEX stocktracker ',b' INDEX public ',1)
    with pytest.raises(backup.OperationFailure):backup.validate_toc(changed)


def test_backup_refuses_committed_fictional_records_without_exporting_anything(watch):
    from backend.app.operations import backup
    label=name()
    with pytest.raises(backup.OperationFailure) as error:backup.create_backup(watch.databases.app_target,label,confirm=True)
    assert error.value.error=='BACKUP_REQUIRES_EMPTY_APPLICATION_TABLES'
    assert not (backup.ARTIFACT_ROOT/label).exists()


@pytest.mark.parametrize('mode',['no_confirmation','dev_target','migration_role'])
def test_backup_rejects_unsafe_capability_before_connecting(databases,monkeypatch,mode):
    from backend.app.operations import backup
    target=databases.app_target
    if mode=='dev_target':target=replace(target,name='dev',database='stocktracker_v2')
    if mode=='migration_role':target=databases.migration_target
    def forbidden(*args,**kwargs):raise AssertionError('Unsafe target reached a connection.')
    monkeypatch.setattr(backup,'readonly',forbidden)
    with pytest.raises(backup.OperationFailure):backup.create_backup(target,name(),confirm=mode!='no_confirmation')


def test_failed_dump_removes_credentials_and_partial_archive_without_success_manifest(databases,monkeypatch):
    from backend.app.operations import backup
    label=name();original=backup.run_tool
    def fail(tool,args,**kwargs):
        if tool=='pg_dump' and args!=['--version']:
            password=databases.app_target.settings.url.password
            assert all(password not in argument for argument in args)
            assert 'PGPASSWORD' not in kwargs['env'] and 'PGSERVICE' not in kwargs['env']
            (backup.ARTIFACT_ROOT/label/'archive.partial').write_bytes(b'PGDMP-FICTIONAL-PARTIAL')
            raise backup.OperationFailure('POSTGRES_TOOL_FAILED_OR_INTERRUPTED',6)
        return original(tool,args,**kwargs)
    monkeypatch.setattr(backup,'run_tool',fail)
    with pytest.raises(backup.OperationFailure):backup.create_backup(databases.app_target,label,confirm=True)
    folder=backup.ARTIFACT_ROOT/label
    assert folder.exists() and not list(folder.iterdir())


def test_failed_archive_validation_cannot_leave_a_success_manifest(databases,monkeypatch):
    from backend.app.operations import backup
    label=name()
    def fail(raw):raise backup.OperationFailure('BACKUP_ARCHIVE_CONTENTS_REJECTED',6)
    monkeypatch.setattr(backup,'validate_toc',fail)
    with pytest.raises(backup.OperationFailure):backup.create_backup(databases.app_target,label,confirm=True)
    folder=backup.ARTIFACT_ROOT/label
    assert not (folder/'manifest.json').exists()
    assert not (folder/'connection.pgpass').exists()
