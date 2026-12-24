"""Archive integrity, destination confinement and failure policy are real behavior."""
import hashlib
import importlib.util
import json
import subprocess
import os
import pytest
from backend.app.database.migrations import REVISION,TABLES


def backup_module():
    assert importlib.util.find_spec('backend.app.operations.backup') is not None, 'Guarded backup support is missing.'
    from backend.app.operations import backup
    return backup


def archive_fixture(tmp_path):
    folder=tmp_path/'fixture';folder.mkdir()
    archive=folder/'archive.dump';archive.write_bytes(b'PGDMP-FICTIONAL-INTEGRITY-UNIT-ONLY')
    data={'version':1,'format':'custom','database':'stocktracker_v2_test','role':'stocktracker_app',
        'schema':'stocktracker','revision':REVISION,'tables':sorted(TABLES|{'alembic_version'}),
        'constraints':287,'non_primary_indexes':78,'business_rows':0,
        'dump_version':'18.6','created_at':'2026-10-18T00:00:00+00:00',
        'size':archive.stat().st_size,'sha256':hashlib.sha256(archive.read_bytes()).hexdigest()}
    (folder/'manifest.json').write_text(json.dumps(data),encoding='utf-8')
    return folder,data


@pytest.mark.parametrize('name',[None,'','..','.','../escape','a/../b','a/b','a\\b','C:\\private',
    '/absolute','--flag','with space','UPPER','a'*49,'name.dump'])
def test_backup_destinations_reject_unsafe_or_ambiguous_names(tmp_path,monkeypatch,name):
    backup=backup_module();monkeypatch.setattr(backup,'ARTIFACT_ROOT',tmp_path)
    with pytest.raises(backup.OperationFailure):backup.safe_destination(name)


def test_existing_destination_cannot_be_overwritten(tmp_path,monkeypatch):
    backup=backup_module();monkeypatch.setattr(backup,'ARTIFACT_ROOT',tmp_path)
    (tmp_path/'existing').mkdir();(tmp_path/'existing'/'evidence').write_text('keep',encoding='utf-8')
    with pytest.raises(backup.OperationFailure):backup.safe_destination('existing')
    assert (tmp_path/'existing'/'evidence').read_text()=='keep'


def test_manifest_integrity_is_not_reported_as_archive_readability_or_restore(tmp_path):
    backup=backup_module();folder,_=archive_fixture(tmp_path)
    result=backup.validate_manifest(folder)
    assert result['integrity']=='HASH_MATCH' and result['actual_restore']=='ACTUAL_RESTORE_NOT_TESTED'
    assert result['archive_readability']=='NOT_YET_CHECKED'


@pytest.mark.parametrize('field,value',[('version',2),('format','plain'),('database','stocktracker_v2'),
    ('role','postgres'),('schema','public'),('revision','20261017_0009'),('tables',[]),
    ('sha256','0'*64),('size',1),('business_rows',1),('dump_version','17.0'),
    ('created_at','FICTIONAL_PRIVATE_INPUT'),('constraints',0),('constraints',247),
    ('non_primary_indexes',0),('non_primary_indexes',67),('extra','FICTIONAL_PRIVATE_INPUT')])
def test_corrupt_or_inconsistent_manifest_is_rejected_without_raw_output(tmp_path,field,value):
    backup=backup_module();folder,data=archive_fixture(tmp_path);data[field]=value
    (folder/'manifest.json').write_text(json.dumps(data),encoding='utf-8')
    with pytest.raises(backup.OperationFailure) as error:backup.validate_manifest(folder)
    assert 'FICTIONAL_PRIVATE_INPUT' not in str(error.value)


@pytest.mark.parametrize('corruption',['archive','manifest','missing_manifest','missing_archive','oversized_manifest','bad_magic'])
def test_partial_missing_corrupted_artifacts_never_validate(tmp_path,corruption):
    backup=backup_module();folder,data=archive_fixture(tmp_path)
    if corruption=='archive':(folder/'archive.dump').write_bytes(b'changed')
    elif corruption=='manifest':(folder/'manifest.json').write_text('{',encoding='utf-8')
    elif corruption=='missing_manifest':(folder/'manifest.json').unlink()
    elif corruption=='missing_archive':(folder/'archive.dump').unlink()
    elif corruption=='oversized_manifest':(folder/'manifest.json').write_text('x'*20000,encoding='utf-8')
    else:
        raw=b'NOT_A_POSTGRES_ARCHIVE';(folder/'archive.dump').write_bytes(raw)
        data.update(size=len(raw),sha256=hashlib.sha256(raw).hexdigest())
        (folder/'manifest.json').write_text(json.dumps(data),encoding='utf-8')
    with pytest.raises(backup.OperationFailure):backup.validate_manifest(folder)


@pytest.mark.parametrize('failure',['timeout','exit','stderr','oversized_output'])
def test_tool_failures_are_sanitized_and_never_count_as_success(monkeypatch,failure):
    backup=backup_module()
    def run(*args,**kwargs):
        if failure=='timeout':raise subprocess.TimeoutExpired(['FICTIONAL_PRIVATE_INPUT'],1)
        return subprocess.CompletedProcess([],1 if failure=='exit' else 0,
            b'x'*(2*1024*1024) if failure=='oversized_output' else b'',
            b'FICTIONAL_PRIVATE_INPUT' if failure=='stderr' else b'')
    monkeypatch.setattr(backup.subprocess,'run',run)
    with pytest.raises(backup.OperationFailure) as error:backup.run_tool('pg_restore',['--version'])
    assert 'FICTIONAL_PRIVATE_INPUT' not in str(error.value)


def test_tools_cannot_accept_an_arbitrary_executable():
    backup=backup_module()
    with pytest.raises(backup.OperationFailure):backup.run_tool('powershell',['-Command','FICTIONAL_PRIVATE_INPUT'])


@pytest.mark.parametrize('label',['stocktracker_v2','stocktracker_v2_test','unprovisioned_scratch'])
def test_no_restore_executor_is_constructed_from_operator_names(label):
    backup=backup_module()
    with pytest.raises(backup.OperationFailure):backup.reject_restore_target(label)


def test_archive_toc_requires_full_expected_schema_and_migration_data():
    backup=backup_module()
    lines=['1; 0 0 SCHEMA - stocktracker stocktracker_migrator']
    for number,name in enumerate(sorted(TABLES|{'alembic_version'}),2):
        lines += [f'{number}; 0 0 TABLE stocktracker {name} stocktracker_migrator',
            f'{number+100}; 0 0 TABLE DATA stocktracker {name} stocktracker_migrator']
    # A table/data-only archive is incomplete even when its manifest claims the
    # original source constraint/index counts. Expected literals are hand checked.
    with pytest.raises(backup.OperationFailure):backup.validate_toc('\n'.join(lines).encode())
    for bad in [lines[:-1],lines+['900; 0 0 FUNCTION stocktracker dangerous() stocktracker_migrator'],
                lines+['901; 0 0 TABLE public unrelated postgres'],
                lines+['902; 0 0 INDEX public unrelated postgres']]:
        with pytest.raises(backup.OperationFailure):backup.validate_toc('\n'.join(bad).encode())


@pytest.mark.parametrize('location',['root','destination'])
def test_real_directory_junctions_cannot_redirect_artifacts(tmp_path,monkeypatch,location):
    backup=backup_module();outside=tmp_path/'outside';outside.mkdir()
    protected=outside/'keep';protected.write_text('untouched',encoding='utf-8')
    base=tmp_path/'base';base.mkdir();junction=base/'linked'
    if os.name=='nt':
        import _winapi
        _winapi.CreateJunction(str(outside),str(junction))
    else:os.symlink(outside,junction,target_is_directory=True)
    try:
        monkeypatch.setattr(backup,'ARTIFACT_ROOT',junction if location=='root' else base)
        with pytest.raises(backup.OperationFailure):backup.safe_destination('fresh' if location=='root' else 'linked',must_exist=location=='destination')
        assert protected.read_text()=='untouched'
    finally:
        if os.name=='nt':junction.rmdir()
        else:junction.unlink()
    assert protected.exists()


def test_real_pg_restore_rejects_a_hash_matching_but_unreadable_archive(tmp_path,monkeypatch):
    backup=backup_module();folder,_=archive_fixture(tmp_path)
    monkeypatch.setattr(backup,'ARTIFACT_ROOT',tmp_path)
    with pytest.raises(backup.OperationFailure) as caught:backup.verify_backup('fixture')
    assert caught.value.error=='POSTGRES_TOOL_FAILED_OR_INTERRUPTED'
