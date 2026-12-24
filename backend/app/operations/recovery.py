"""Populated snapshot -> fresh isolated cluster -> actual verified restore. Local operator only."""
from datetime import UTC,datetime,timedelta
import hashlib
import json
from pathlib import Path
import re
import os
import shutil
import subprocess
import time
from sqlalchemy import text
from sqlalchemy.engine import URL
from ..database import migrations as m
from ..database.config import DatabaseSettings
from ..database.safety import Target,assert_permissions
from ..database.session import build_engine
from ..observations.config import ROOT
from .backup import no_indirection,private_directory,tool_versions,validate_toc
from .diagnostics import OperationFailure,readonly,validate_inspection_target
from .disposable import DisposableCluster,private_auth,tool

MAX_ARCHIVE=32*1024*1024


def destination(name):
    if not isinstance(name,str) or not re.fullmatch(r'recovery-[a-z0-9][a-z0-9-]{0,38}',name):
        raise OperationFailure('RECOVERY_NAME_REJECTED',7)
    path=no_indirection(ROOT/'.local-operations/recovery'/name)
    if path.exists():raise OperationFailure('RECOVERY_OVERWRITE_REJECTED',7)
    return path


def archive_hash(path):
    path=no_indirection(path)
    if not path.is_file() or not 5<path.stat().st_size<=MAX_ARCHIVE:raise OperationFailure('RECOVERY_ARCHIVE_REJECTED',7)
    with path.open('rb') as f:
        if f.read(5)!=b'PGDMP':raise OperationFailure('RECOVERY_ARCHIVE_REJECTED',7)
        f.seek(0);return hashlib.file_digest(f,'sha256').hexdigest()


def check_archive(path,expected):
    if not isinstance(expected,str) or not re.fullmatch('[a-f0-9]{64}',expected) or archive_hash(path)!=expected:
        raise OperationFailure('RECOVERY_ARCHIVE_HASH_REJECTED',7)


def fingerprints(connection,revision):
    """Bounded canonical row hashes; never persist or print actual row values."""
    result={};total=0
    for name in sorted(m.REVISION_TABLES[revision]|{'alembic_version'}):
        hashes=[]
        for value in connection.execute(text('SELECT to_jsonb(t)::text FROM stocktracker.'+name+' t')).scalars():
            raw=value.encode('utf-8');total+=len(raw)
            if len(hashes)>=100000 or total>MAX_ARCHIVE:raise OperationFailure('RECOVERY_SNAPSHOT_TOO_LARGE',7)
            hashes.append(hashlib.sha256(raw).hexdigest())
        result[name]={'count':len(hashes),'sha256':hashlib.sha256(''.join(sorted(hashes)).encode()).hexdigest()}
    return result


def validate_default_grants(rows):
    for owner,kind,grantee,privilege,grantable in rows:
        if (owner not in {'postgres','stocktracker_migrator'} or kind!='r' or grantee!='stocktracker_app'
                or privilege not in {'SELECT','INSERT','UPDATE','DELETE'} or grantable is not False):
            raise OperationFailure('SOURCE_DEFAULT_ACL_REVIEW_REQUIRED',7)


def default_grants(connection):
    rows=[list(row) for row in connection.execute(text("SELECT pg_get_userbyid(d.defaclrole),d.defaclobjtype,pg_get_userbyid(a.grantee),a.privilege_type,a.is_grantable FROM pg_default_acl d JOIN pg_namespace n ON n.oid=d.defaclnamespace CROSS JOIN LATERAL aclexplode(d.defaclacl) a WHERE n.nspname='stocktracker' ORDER BY 1,2,3,4"))]
    validate_default_grants(rows);return rows


def reviewed_restore_list(raw):
    selected=[]
    for line in raw.splitlines():
        if ' DEFAULT ACL ' in line:
            owner=line.split()[-1]
            if owner not in {'postgres','stocktracker_migrator'}:raise OperationFailure('SOURCE_DEFAULT_ACL_REVIEW_REQUIRED',7)
            if owner=='postgres':continue
        selected.append(line)
    return '\n'.join(selected)+'\n'


def restore_default_grants(cluster,database,rows):
    from psycopg import sql
    validate_default_grants(rows)
    with cluster.connect(database,'stocktracker_drill_admin') as c,c.transaction():
        for owner,kind,grantee,privilege,grantable in rows:
            if owner=='postgres':
                c.execute(sql.SQL('ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA stocktracker GRANT {} ON TABLES TO stocktracker_app').format(sql.SQL(privilege)))


def snapshot(target,folder):
    with readonly(target) as s:
        s.execute(text("SET LOCAL timezone='UTC'"));heads=m.migration_context(s.connection()).get_current_heads()
        if heads!=(m.REVISION,):raise OperationFailure('RECOVERY_REVISION_REVIEW_REQUIRED',7)
        revision=heads[0];schema=m.verify_schema(s.connection(),revision=revision)
        rows=fingerprints(s.connection(),revision)
        locale=s.execute(text("SELECT pg_encoding_to_char(encoding),datcollate,datctype,datlocprovider FROM pg_database WHERE datname=current_database()" )).one()
        exported=s.scalar(text('SELECT pg_export_snapshot()'));url=target.settings.url
        path=folder/'archive.partial'
        with private_auth(folder,host=url.host,port=url.port or 5432,database=target.database,role=target.role,password=url.password,readonly=True,sslmode=url.query.get('sslmode','prefer')) as env:
            tool('pg_dump',['--format=custom','--schema=stocktracker','--no-password','--lock-wait-timeout=5s',
                '--host='+url.host,'--port='+str(url.port or 5432),'--username='+target.role,'--dbname='+target.database,
                '--snapshot='+exported,'--file='+str(path)],env=env)
        digest=archive_hash(path);path.rename(folder/'archive.dump')
        source={'source':target.name,'database':target.database,'revision':revision,'row_fingerprints':rows,
            'business_records':sum(v['count'] for k,v in rows.items() if k!='alembic_version'),
            'constraints':schema['constraints'],'non_primary_indexes':schema['indexes_including_unique'],
            'locale':dict(zip(('encoding','collate','ctype','provider'),locale)),'sha256':digest}
        source['default_grants']=default_grants(s.connection())
        return source


def validate_contents(archive,revision):
    if revision!=m.REVISION:raise OperationFailure('RECOVERY_REVISION_REVIEW_REQUIRED',7)
    raw=tool('pg_restore',['--list',str(archive)]).stdout
    validate_toc(raw)
    with (archive.parent/'restore-reviewed.list').open('x',encoding='utf-8') as f:f.write(reviewed_restore_list(raw.decode('utf-8')))
    tool('pg_restore',['--no-owner','--file='+os.devnull,str(archive)])


def refusal_checks(folder,digest,source_port):
    from .disposable import reject_target
    corrupt=folder/'corrupt.partial'
    try:
        shutil.copyfile(folder/'archive.dump',corrupt)
        with corrupt.open('r+b') as f:
            f.seek(-1,2);old=f.read(1);f.seek(-1,2);f.write(bytes([old[0]^1]))
        try:check_archive(corrupt,digest)
        except OperationFailure:pass
        else:raise OperationFailure('CORRUPTION_REFUSAL_UNCONFIRMED',7)
        for name in ('stocktracker_v2','stocktracker_v2_test'):
            try:reject_target(name,source_port,source_port)
            except OperationFailure:pass
            else:raise OperationFailure('WRONG_TARGET_REFUSAL_UNCONFIRMED',7)
    finally:corrupt.unlink(missing_ok=True)


def empty(cluster,database):
    with cluster.connect(database,'stocktracker_drill_admin') as c:
        return c.execute("SELECT NOT EXISTS(SELECT 1 FROM pg_namespace WHERE nspname='stocktracker')").fetchone()[0]


def restore(cluster,database,archive,digest,*,role='stocktracker_migrator',deny=False):
    cluster.guard(database);check_archive(archive,digest)
    if not empty(cluster,database):raise OperationFailure('RESTORE_REQUIRES_FRESH_EMPTY_TARGET',7)
    with cluster.environment(database,role) as env:
        result=tool('pg_restore',[*cluster.args(database,role),'--no-owner','--single-transaction','--exit-on-error','--use-list='+str(archive.parent/'restore-reviewed.list'),str(archive)],
            env=env,expected_failure=deny)
    check_archive(archive,digest)
    if deny:
        if b'permission denied' not in result.stderr.lower() or not empty(cluster,database):
            raise OperationFailure('RESTORE_PRIVILEGE_REFUSAL_UNCONFIRMED',7)
    else:cluster.seal(database)


def verify_restored(cluster,database,source):
    result={}
    for role,purpose in [('stocktracker_app','application'),('stocktracker_migrator','migration')]:
        settings=DatabaseSettings(URL.create('postgresql+psycopg',username=role,password=cluster.passwords[role],host='127.0.0.1',port=cluster.port,database=database))
        target=Target(settings,database,role,'disposable',purpose);engine=build_engine(settings)
        try:
            with engine.connect() as c,c.begin():
                c.exec_driver_sql('SET TRANSACTION READ ONLY');c.exec_driver_sql("SET LOCAL timezone='UTC'")
                assert_permissions(c,target);schema=m.verify_schema(c,revision=source['revision'])
                if m.migration_context(c).get_current_heads()!=(source['revision'],) or fingerprints(c,source['revision'])!=source['row_fingerprints']:
                    raise OperationFailure('RESTORED_RECORDS_OR_REVISION_DIFFER',7)
                if default_grants(c)!=source['default_grants']:raise OperationFailure('RESTORED_DEFAULT_GRANTS_DIFFER',7)
                result={'revision':source['revision'],'tables':len(schema['tables']),'records':source['business_records'],
                    'constraints':schema['constraints'],'non_primary_indexes':schema['indexes_including_unique'],
                    'row_hashes_match':True,'both_roles_restricted':True,'drift':False}
                result['default_grants_match']=True
        finally:engine.dispose()
    return result


def interruption_drill(cluster,database,archive,digest):
    """Terminate a real SQL restore while all its writes are still uncommitted."""
    import os
    from .backup import TOOLS
    cluster.guard(database);check_archive(archive,digest)
    if not empty(cluster,database):raise OperationFailure('RESTORE_REQUIRES_FRESH_EMPTY_TARGET',7)
    script=cluster.folder/'interruption.partial.sql';log=cluster.folder/'interruption-private.log';process=None
    try:
        tool('pg_restore',['--no-owner','--use-list='+str(archive.parent/'restore-reviewed.list'),'--file='+str(script),str(archive)])
        with script.open('a',encoding='utf-8') as f:f.write('\nSELECT pg_sleep(30);\n')
        with cluster.environment(database,'stocktracker_migrator') as env,script.open('rb') as stdin,log.open('wb') as output:
            process=subprocess.Popen([str(TOOLS/'psql.exe'),*cluster.args(database,'stocktracker_migrator'),
                '--no-psqlrc','--single-transaction','--set=ON_ERROR_STOP=1'],stdin=stdin,stdout=output,stderr=output,
                env=env,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            deadline=time.monotonic()+10;observed=False
            with cluster.connect(database,'stocktracker_drill_admin') as c:
                while time.monotonic()<deadline and process.poll() is None:
                    row=c.execute("SELECT pid FROM pg_stat_activity WHERE datname=%s AND application_name='stocktracker_recovery_drill' AND usename='stocktracker_migrator' AND query='SELECT pg_sleep(30);' AND backend_xid IS NOT NULL",(database,)).fetchone()
                    if row:
                        observed=c.execute('SELECT pg_terminate_backend(%s)',(row[0],)).fetchone()[0];break
                    time.sleep(.05)
            code=process.wait(timeout=10)
        if not observed or code==0 or not empty(cluster,database):raise OperationFailure('INTERRUPTED_RESTORE_ROLLBACK_UNCONFIRMED',7)
        return True
    finally:
        if process is not None and process.poll() is None:process.kill();process.wait(timeout=10)
        script.unlink(missing_ok=True)


def retention_plan(root=None):
    root=no_indirection(root or ROOT/'.local-operations/recovery');items=[]
    if root.exists():
        for folder in sorted(root.iterdir()):
            folder=no_indirection(folder)
            if not folder.is_dir():continue
            try:
                manifest=folder/'manifest.json'
                if manifest.stat().st_size>65536:raise ValueError()
                data=json.loads(manifest.read_text(encoding='utf-8'))
                when=datetime.fromisoformat(data['completed_at'])
                source=data['source'];name=source['source'];revision=source['revision']
                if (name not in {'dev','test'} or source['database']!={'dev':'stocktracker_v2','test':'stocktracker_v2_test'}[name]
                        or revision not in m.REVISION_TABLES or when>datetime.now(UTC)):raise ValueError()
                if data['actual_restore']!='VERIFIED' or data['cluster_stopped'] is not True or when.utcoffset()!=timedelta(0) or (folder/'cluster/postmaster.pid').exists():raise ValueError()
                check_archive(folder/'archive.dump',data['source']['sha256'])
                items.append({'name':folder.name,'source':name,'revision':revision,'completed_at':when.isoformat(),'action':'KEEP_VERIFIED'})
            except Exception:items.append({'name':folder.name,'action':'KEEP_INCOMPLETE'})
    cohorts={}
    for item in items:
        if item['action']=='KEEP_VERIFIED':cohorts.setdefault((item['source'],item['revision']),[]).append(item)
    for cohort in cohorts.values():
        for i in sorted(cohort,key=lambda i:i['completed_at'],reverse=True)[2:]:
            if datetime.now(UTC)-datetime.fromisoformat(i['completed_at'])>timedelta(days=30):i['action']='REVIEW_PRIVATE_ARCHIVAL'
    return {'automatic_deletion':False,'minimum_verified_copies':2,'scope':'SOURCE_DATABASE_AND_REVISION','review_after_days':30,'items':items}


def run_drill(target,name,*,confirm=False):
    if confirm is not True:raise OperationFailure('EXPLICIT_ISOLATED_RESTORE_REQUIRED',7)
    validate_inspection_target(target)
    if target.purpose!='application':raise OperationFailure('RESTRICTED_BACKUP_ROLE_REQUIRED',7)
    folder=destination(name)
    ignored=subprocess.run(['git','check-ignore','--quiet','--',str(folder)],cwd=ROOT,capture_output=True,timeout=5)
    if ignored.returncode:raise OperationFailure('RECOVERY_DIRECTORY_NOT_IGNORED',7)
    versions=tool_versions();start=time.monotonic()
    for parent in (folder.parent.parent,folder.parent):private_directory(parent)
    folder.mkdir();private_directory(folder)
    state=folder/'state.json'
    def record(status):state.write_text(json.dumps({'state':status})+'\n',encoding='utf-8')
    record('INCOMPLETE')
    try:
        source=snapshot(target,folder);archive=folder/'archive.dump'
        validate_contents(archive,source['revision']);check_archive(archive,source['sha256'])
        refusal_checks(folder,source['sha256'],target.settings.url.port or 5432)
        with DisposableCluster(folder,target.settings.url.port or 5432) as cluster:
            db=cluster.create_database('ok',source['locale']);record('RESTORING')
            restore(cluster,db,archive,source['sha256'])
            restore_default_grants(cluster,db,source['default_grants']);restored=verify_restored(cluster,db,source)
            denied=cluster.create_database('deny',source['locale']);restore(cluster,denied,archive,source['sha256'],role='stocktracker_app',deny=True)
            interrupted=cluster.create_database('interrupt',source['locale']);interruption_drill(cluster,interrupted,archive,source['sha256'])
        with readonly(target) as s:
            s.execute(text("SET LOCAL timezone='UTC'"))
            if fingerprints(s.connection(),source['revision'])!=source['row_fingerprints']:raise OperationFailure('SOURCE_CHANGED_DURING_DRILL',7)
        result={'actual_restore':'VERIFIED','cluster_stopped':cluster.stopped,'source':source,'restored':restored,
            'restored_database':db,'isolated_system_identifier':cluster.system_id,'tools':versions,
            'interrupted_restore_rolled_back':True,'insufficient_privileges_rejected':True,
            'corrupted_archive_rejected':True,'live_targets_rejected':True,
            'completed_at':datetime.now(UTC).isoformat(),'elapsed_seconds':round(time.monotonic()-start,3)}
        (folder/'manifest.partial').write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')
        (folder/'manifest.partial').rename(folder/'manifest.json');record('VERIFIED')
        # Public operator result omits table fingerprints, account values and archive contents.
        return {k:v for k,v in result.items() if k!='source'}|{'source_revision':source['revision'],'source_records':source['business_records'],'name':name}
    except OperationFailure:record('FAILED');raise
    except Exception:record('FAILED');raise OperationFailure('RECOVERY_DRILL_UNCONFIRMED',7) from None
    finally:
        for leaf in ('archive.partial','manifest.partial'): (folder/leaf).unlink(missing_ok=True)
