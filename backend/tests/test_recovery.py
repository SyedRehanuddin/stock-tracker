"""The recovery drill cannot accept a production restore destination or archive."""
import importlib.util
from pathlib import Path
import pytest


def recovery():
    assert importlib.util.find_spec('backend.app.operations.recovery') is not None,'Isolated populated restore drill is missing'
    from backend.app.operations import recovery
    return recovery


def test_populated_restore_has_a_separate_guarded_entry_point():
    assert callable(recovery().run_drill)


@pytest.mark.parametrize('name',['..','../outside','stocktracker_v2','stocktracker_v2_test','UPPER','a/b','--flag','a'*49])
def test_disposable_names_cannot_be_live_database_names_or_paths(name):
    module=recovery()
    with pytest.raises(module.OperationFailure):module.destination(name)


@pytest.mark.parametrize('confirmation',[False,None,1,'true'])
def test_confirmation_is_required_before_connecting_or_creating_artifacts(monkeypatch,confirmation):
    module=recovery()
    monkeypatch.setattr(module,'readonly',lambda *a:pytest.fail('Connected before confirmation'))
    with pytest.raises(module.OperationFailure):module.run_drill(None,'recovery-unit',confirm=confirmation)


def test_existing_recovery_directory_cannot_be_overwritten(tmp_path,monkeypatch):
    module=recovery();monkeypatch.setattr(module,'ROOT',tmp_path)
    path=tmp_path/'.local-operations/recovery/recovery-unit';path.mkdir(parents=True)
    with pytest.raises(module.OperationFailure):module.destination('recovery-unit')


def test_archive_corruption_is_rejected_before_a_restore(tmp_path):
    module=recovery();path=tmp_path/'archive.dump';path.write_bytes(b'PGDMP-SYNTHETIC')
    expected=module.archive_hash(path);path.write_bytes(b'PGDMP-CHANGED')
    with pytest.raises(module.OperationFailure):module.check_archive(path,expected)


def test_retention_never_proposes_deleting_unverified_or_latest_copies(tmp_path):
    module=recovery();folder=tmp_path/'recovery';folder.mkdir()
    (folder/'incomplete').mkdir()
    plan=module.retention_plan(folder)
    assert plan['automatic_deletion'] is False
    assert plan['items'][0]['action']=='KEEP_INCOMPLETE'


def test_scratch_capability_cannot_point_to_existing_server_or_live_names():
    module=recovery()
    from backend.app.operations.disposable import reject_target
    for database,port in [('stocktracker_v2',55001),('stocktracker_v2_test',55001),('stocktracker_recovery_0123456789ab',5432)]:
        with pytest.raises(module.OperationFailure):reject_target(database,port,5432)


def test_initialization_environment_has_trusted_windows_paths_not_inherited_secrets(monkeypatch):
    from backend.app.operations import disposable
    monkeypatch.setenv('PATH','UNTRUSTED_PATH');monkeypatch.setenv('PGPASSWORD','SYNTHETIC_ONLY')
    monkeypatch.setenv('PGHOSTADDR','203.0.113.1');monkeypatch.setenv('CLAIR_API_KEY','SYNTHETIC_ONLY')
    env=disposable.cluster_environment()
    assert env['PATH']==str(disposable.TOOLS)+';'+str(Path(env['SystemRoot'])/'System32')
    assert env['COMSPEC']==str(Path(env['SystemRoot'])/'System32/cmd.exe')
    assert not {'PGPASSWORD','PGHOSTADDR','CLAIR_API_KEY'}&env.keys()


def test_private_passfile_preserves_source_tls_policy_and_is_removed(tmp_path):
    from backend.app.operations import disposable
    with disposable.private_auth(tmp_path,host='localhost',port=5432,database='stocktracker_v2',role='stocktracker_app',password='SYNTHETIC_ONLY',readonly=True,sslmode='require') as env:
        assert env['PGSSLMODE']=='require' and Path(env['PGPASSFILE']).is_file()
        assert 'default_transaction_read_only=on' in env['PGOPTIONS'] and 'PGPASSWORD' not in env
    assert not list(tmp_path.iterdir())


def test_daemon_control_uses_regular_private_logs_not_inheritable_capture_pipes(tmp_path,monkeypatch):
    import subprocess
    from backend.app.operations import disposable
    def fake(args,**kwargs):
        assert not kwargs.get('capture_output',False)
        assert kwargs['stdout'].name==str(tmp_path/'control.log')
        assert kwargs['stderr']==subprocess.STDOUT
        return subprocess.CompletedProcess(args,0)
    monkeypatch.setattr(disposable.subprocess,'run',fake)
    disposable.tool('pg_ctl',['--version'],diagnostic=tmp_path/'control.log')


def test_corrupt_archive_cannot_reach_target_authentication(tmp_path,monkeypatch):
    from types import SimpleNamespace
    module=recovery();archive=tmp_path/'archive.dump';archive.write_bytes(b'PGDMP-SYNTHETIC')
    def forbidden(*a,**k):pytest.fail('Corrupt archive reached target authentication')
    cluster=SimpleNamespace(guard=lambda *a:None,environment=forbidden,connect=forbidden)
    with pytest.raises(module.OperationFailure):module.restore(cluster,'unreachable',archive,'0'*64)


def test_role_without_backup_permission_is_rejected_before_any_artifact(monkeypatch):
    from types import SimpleNamespace
    module=recovery();monkeypatch.setattr(module,'validate_inspection_target',lambda *a:None)
    monkeypatch.setattr(module,'destination',lambda *a:pytest.fail('Created artifact for migration role'))
    with pytest.raises(module.OperationFailure):module.run_drill(SimpleNamespace(purpose='migration'),'recovery-unit',confirm=True)


@pytest.mark.parametrize('failure',['exit','stderr','oversized','timeout'])
def test_tool_errors_are_sanitized_and_never_publish_private_diagnostics(monkeypatch,failure):
    import subprocess
    from backend.app.operations import disposable
    def fake(*a,**k):
        if failure=='timeout':raise subprocess.TimeoutExpired('SYNTHETIC_PRIVATE',1)
        return subprocess.CompletedProcess([],1 if failure=='exit' else 0,b'x'*(1048577 if failure=='oversized' else 0),b'SYNTHETIC_PRIVATE' if failure=='stderr' else b'')
    monkeypatch.setattr(disposable.subprocess,'run',fake)
    with pytest.raises(disposable.OperationFailure) as error:disposable.tool('pg_restore',['--version'])
    assert 'SYNTHETIC_PRIVATE' not in str(error.value)


def test_temporary_passfile_is_removed_on_interruption(tmp_path):
    from backend.app.operations.disposable import private_auth
    with pytest.raises(KeyboardInterrupt):
        with private_auth(tmp_path,host='localhost',port=5432,database='stocktracker_v2',role='stocktracker_app',password='SYNTHETIC_ONLY'):
            raise KeyboardInterrupt
    assert not list(tmp_path.iterdir())


def test_retention_preserves_two_verified_copies_and_all_incomplete_evidence(tmp_path):
    import json
    from datetime import UTC,datetime,timedelta
    module=recovery();root=tmp_path/'recovery';root.mkdir()
    for i in range(3):
        folder=root/str(i);folder.mkdir();archive=folder/'archive.dump';archive.write_bytes(b'PGDMP-SYNTHETIC')
        (folder/'manifest.json').write_text(json.dumps({'completed_at':(datetime.now(UTC)-timedelta(days=100+i)).isoformat(),'actual_restore':'VERIFIED','cluster_stopped':True,'source':{'sha256':module.archive_hash(archive),'source':'dev','database':'stocktracker_v2','revision':'20261027_0023'}}),encoding='utf-8')
    (root/'incomplete').mkdir()
    plan=module.retention_plan(root);actions={i['name']:i['action'] for i in plan['items']}
    assert actions=={'0':'KEEP_VERIFIED','1':'KEEP_VERIFIED','2':'REVIEW_PRIVATE_ARCHIVAL','incomplete':'KEEP_INCOMPLETE'}
    assert plan['automatic_deletion'] is False


def test_operator_arguments_cannot_accept_arbitrary_targets_or_echo_secrets(capsys):
    from tools.postgres_recovery_drill import main
    assert main(['drill','--restore-target','SYNTHETIC_PRIVATE'])==2
    assert 'SYNTHETIC_PRIVATE' not in capsys.readouterr().out


def test_only_reviewed_legacy_default_acl_is_deferred_to_isolated_bootstrap():
    module=recovery()
    lines='1; 826 1 DEFAULT ACL stocktracker DEFAULT PRIVILEGES FOR TABLES postgres\n2; 826 2 DEFAULT ACL stocktracker DEFAULT PRIVILEGES FOR TABLES stocktracker_migrator\n3; 0 0 TABLE stocktracker users stocktracker_migrator\n'
    filtered=module.reviewed_restore_list(lines)
    assert '1; ' not in filtered and '2; ' in filtered and '3; ' in filtered
    with pytest.raises(module.OperationFailure):module.reviewed_restore_list(lines.replace(' postgres',' arbitrary_role'))


def test_default_acl_snapshot_cannot_elevate_or_add_unreviewed_grantees():
    module=recovery()
    for row in [('postgres','r','stocktracker_app','SELECT',True),('postgres','r','PUBLIC','SELECT',False),('unreviewed','r','stocktracker_app','SELECT',False)]:
        with pytest.raises(module.OperationFailure):module.validate_default_grants([row])


def test_retention_cannot_count_test_or_other_revision_copies_as_development_redundancy(tmp_path):
    import json
    from datetime import UTC,datetime,timedelta
    module=recovery()
    for name,source,revision,age in [('dev-a','dev','20261027_0023',100),('dev-b','dev','20261027_0023',101),('dev-c','dev','20261027_0023',102),('test-a','test','20261027_0023',1),('test-b','test','20261027_0023',2),('historic','dev','20261027_0022',300)]:
        f=tmp_path/name;f.mkdir();archive=f/'archive.dump';archive.write_bytes(b'PGDMP-SYNTHETIC')
        (f/'manifest.json').write_text(json.dumps({'completed_at':(datetime.now(UTC)-timedelta(days=age)).isoformat(),'actual_restore':'VERIFIED','cluster_stopped':True,'source':{'sha256':module.archive_hash(archive),'source':source,'database':'stocktracker_v2' if source=='dev' else 'stocktracker_v2_test','revision':revision}}),encoding='utf-8')
    actions={i['name']:i['action'] for i in module.retention_plan(tmp_path)['items']}
    assert actions['dev-a']==actions['dev-b']==actions['historic']=='KEEP_VERIFIED'
    assert actions['dev-c']=='REVIEW_PRIVATE_ARCHIVAL'


def test_retention_clock_anomalies_cannot_count_as_verified_redundancy(tmp_path):
    import json
    from datetime import UTC,datetime,timedelta
    module=recovery();f=tmp_path/'future';f.mkdir();archive=f/'archive.dump';archive.write_bytes(b'PGDMP-SYNTHETIC')
    (f/'manifest.json').write_text(json.dumps({'completed_at':(datetime.now(UTC)+timedelta(days=1)).isoformat(),'actual_restore':'VERIFIED','cluster_stopped':True,'source':{'sha256':module.archive_hash(archive),'source':'dev','database':'stocktracker_v2','revision':'20261027_0023'}}),encoding='utf-8')
    assert module.retention_plan(tmp_path)['items'][0]['action']=='KEEP_INCOMPLETE'
