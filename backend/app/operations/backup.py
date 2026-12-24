"""Empty-test logical backup drill and offline integrity checks; no restore executor."""
import ctypes
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
from datetime import UTC,datetime
from sqlalchemy import text,PrimaryKeyConstraint,UniqueConstraint,ForeignKeyConstraint
from ..database import migrations
from ..observations.config import ROOT
from .diagnostics import OperationFailure,readonly,inspect_target

ARTIFACT_ROOT=ROOT/'.local-operations'/'backups'
TOOLS=Path('C:/Program Files/PostgreSQL/18/bin')
MAX_ARCHIVE=8*1024*1024
MANIFEST_FIELDS={'version','format','database','role','schema','revision','tables','constraints',
    'non_primary_indexes','business_rows','dump_version','created_at','size','sha256'}


def no_indirection(path):
    path=Path(path).absolute()
    for part in [path,*path.parents]:
        if part.is_symlink() or part.is_junction():raise OperationFailure('ARTIFACT_PATH_REJECTED',6)
    return path


def safe_destination(name,*,must_exist=False):
    if not isinstance(name,str) or not re.fullmatch(r'[a-z][a-z0-9-]{0,47}',name):
        raise OperationFailure('ARTIFACT_NAME_REJECTED',6)
    root=no_indirection(ARTIFACT_ROOT);folder=no_indirection(root/name)
    if folder.parent!=root:raise OperationFailure('ARTIFACT_PATH_REJECTED',6)
    if must_exist:
        if not folder.is_dir():raise OperationFailure('ARTIFACT_NOT_FOUND',6)
    elif folder.exists():raise OperationFailure('ARTIFACT_OVERWRITE_REJECTED',6)
    return folder


def private_directory(path):
    """Protect before writing any payload. Windows chmod alone is insufficient."""
    path=no_indirection(path)
    path.mkdir(exist_ok=True)
    if os.name!='nt':os.chmod(path,0o700);return
    sd=ctypes.c_void_p()
    try:
        who=subprocess.run([str(Path(os.environ.get('SystemRoot','C:/Windows'))/'System32'/'whoami.exe'),
            '/user','/fo','csv','/nh'],capture_output=True,timeout=5,check=True)
        match=re.search(rb'S-1-5-21-[0-9-]+',who.stdout)
        if not match:raise ValueError()
        sid=match.group().decode('ascii')
        advapi=ctypes.WinDLL('advapi32',use_last_error=True)
        sddl=f'D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;{sid})'
        if not advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW(ctypes.c_wchar_p(sddl),1,ctypes.byref(sd),None):raise ValueError()
        if not advapi.SetFileSecurityW(ctypes.c_wchar_p(str(path)),ctypes.c_uint32(0x80000004),sd):raise ValueError()
    except Exception:raise OperationFailure('PRIVATE_FILESYSTEM_PERMISSIONS_UNAVAILABLE',6) from None
    finally:
        if sd.value:ctypes.windll.kernel32.LocalFree(sd)


def run_tool(tool,args,*,env=None):
    if tool not in {'pg_dump','pg_restore'}:raise OperationFailure('POSTGRES_TOOL_REJECTED',6)
    # There is deliberately no generic pg_restore execution capability.
    if tool=='pg_restore' and args!=['--version']:
        accepted=(len(args)==2 and args[0]=='--list') or (len(args)==4 and args[:3]==['--no-owner','--no-privileges','--file='+os.devnull])
        if not accepted:raise OperationFailure('RESTORE_EXECUTION_UNAVAILABLE',7)
        archive=no_indirection(args[-1])
        if not archive.is_relative_to(no_indirection(ARTIFACT_ROOT)) or archive.name not in {'archive.dump','archive.partial'}:
            raise OperationFailure('ARTIFACT_PATH_REJECTED',6)
    if tool=='pg_dump' and args!=['--version']:
        prefix=['--format=custom','--schema=stocktracker','--no-password','--lock-wait-timeout=5s']
        if (args[:4]!=prefix or len(args)!=10 or args[4] not in ['--host=127.0.0.1','--host=localhost','--host=::1']
            or not re.fullmatch(r'--port=[0-9]{1,5}',args[5]) or not 1<=int(args[5].split('=')[1])<=65535
            or args[6]!='--username=stocktracker_app' or args[7]!='--dbname=stocktracker_v2_test'
            or not re.fullmatch(r'--snapshot=[0-9A-Fa-f]+-[0-9A-Fa-f]+-[0-9]+',args[8])
            or not args[9].startswith('--file=')):
            raise OperationFailure('POSTGRES_TOOL_REJECTED',6)
        destination=no_indirection(args[9][7:])
        if not destination.is_relative_to(no_indirection(ARTIFACT_ROOT)) or destination.name!='archive.partial':
            raise OperationFailure('ARTIFACT_PATH_REJECTED',6)
    executable=no_indirection(TOOLS/(tool+'.exe'))
    if not executable.is_file():raise OperationFailure('POSTGRES_TOOL_UNAVAILABLE',6)
    try:
        result=subprocess.run([str(executable),*args],capture_output=True,timeout=30,check=False,
            env=env if env is not None else tool_environment(),creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        if result.returncode or result.stderr or len(result.stdout)>1024*1024:raise ValueError()
        return result.stdout
    except Exception:raise OperationFailure('POSTGRES_TOOL_FAILED_OR_INTERRUPTED',6) from None


def tool_environment():
    # Do not inherit PGOPTIONS, PGSERVICE, PGHOSTADDR, PGPASSWORD or telemetry config.
    return {key:os.environ[key] for key in ('SystemRoot','WINDIR','TEMP','TMP') if key in os.environ}


def tool_versions():
    versions={}
    for tool in ('pg_dump','pg_restore'):
        output=run_tool(tool,['--version'])
        match=re.fullmatch(rb'pg_(?:dump|restore) \(PostgreSQL\) (18\.[0-9]+)\s*',output)
        if not match:raise OperationFailure('POSTGRES_TOOL_VERSION_REJECTED',6)
        versions[tool]=match.group(1).decode('ascii')
    return versions


def validate_manifest(folder):
    try:
        folder=no_indirection(folder);archive=no_indirection(folder/'archive.dump');manifest=no_indirection(folder/'manifest.json')
        if not archive.is_file() or not manifest.is_file() or manifest.stat().st_size>16384:raise ValueError()
        data=json.loads(manifest.read_text(encoding='utf-8'))
        if set(data)!=MANIFEST_FIELDS:raise ValueError()
        timestamp=datetime.fromisoformat(data['created_at'])
        expected={'version':1,'format':'custom','database':'stocktracker_v2_test','role':'stocktracker_app',
            'schema':'stocktracker','revision':migrations.REVISION,'tables':sorted(migrations.TABLES|{'alembic_version'}),
            'constraints':298,'non_primary_indexes':81,'business_rows':0}
        if any(type(data[key]) is not type(value) or data[key]!=value for key,value in expected.items()):raise ValueError()
        if timestamp.utcoffset() is None or timestamp.utcoffset().total_seconds()!=0:raise ValueError()
        if not isinstance(data['dump_version'],str) or not re.fullmatch(r'18\.[0-9]+',data['dump_version']):raise ValueError()
        if type(data['size']) is not int or not 5<data['size']<=MAX_ARCHIVE or archive.stat().st_size!=data['size']:raise ValueError()
        if not isinstance(data['sha256'],str) or not re.fullmatch(r'[0-9a-f]{64}',data['sha256']):raise ValueError()
        with archive.open('rb') as stream:
            if stream.read(5)!=b'PGDMP':raise ValueError()
            stream.seek(0);actual=hashlib.file_digest(stream,'sha256').hexdigest()
        if actual!=data['sha256']:raise ValueError()
        return {'integrity':'HASH_MATCH','size':data['size'],'sha256':actual,
            'archive_readability':'NOT_YET_CHECKED','actual_restore':'ACTUAL_RESTORE_NOT_TESTED'}
    except OperationFailure:raise
    except Exception:raise OperationFailure('BACKUP_INTEGRITY_REJECTED',6) from None


def validate_toc(raw):
    try:
        tables=[];data=[];keys=[];foreign_keys=[];indexes=[]
        for line in raw.decode('utf-8').splitlines():
            if not line or line.startswith(';'):continue
            tokens=line.split(';',1)[1].split()[2:]
            if tokens[:2]==['TABLE','DATA']:
                if tokens[2]!='stocktracker':raise ValueError()
                data.append(tokens[3])
            elif tokens[0]=='TABLE':
                if tokens[1]!='stocktracker':raise ValueError()
                tables.append(tokens[2])
            elif tokens[0]=='SCHEMA':
                if tokens[1:3]!=['-','stocktracker']:raise ValueError()
            elif tokens[0] in {'CONSTRAINT','INDEX'}:
                if tokens[1]!='stocktracker':raise ValueError()
                if tokens[0]=='CONSTRAINT':keys.append(tokens[3])
                else:indexes.append(tokens[2])
            elif tokens[:2] in (['FK','CONSTRAINT'],['DEFAULT','ACL']):
                if tokens[2]!='stocktracker':raise ValueError()
                if tokens[0]=='FK':foreign_keys.append(tokens[4])
            elif tokens[0]=='ACL':
                if tokens[1]!='stocktracker' and tokens[1:4]!=['-','SCHEMA','stocktracker']:raise ValueError()
            elif tokens[0] in {'ENCODING','STDSTRINGS','SEARCHPATH'}:
                if tokens[1]!='-':raise ValueError()
            else:raise ValueError()
        expected=migrations.TABLES|{'alembic_version'}
        if set(tables)!=expected or set(data)!=expected or len(tables)!=len(expected) or len(data)!=len(expected):raise ValueError()
        source=migrations.Base.metadata.sorted_tables
        expected_keys={str(c.name) for table in source for c in table.constraints if isinstance(c,(PrimaryKeyConstraint,UniqueConstraint))}
        expected_foreign={str(c.name) for table in source for c in table.constraints if isinstance(c,ForeignKeyConstraint)}
        expected_indexes={str(index.name) for table in source for index in table.indexes}
        # Alembic's own PK is outside application metadata but must also survive.
        # Actual frozen baseline generated by the pinned Alembic 1.20 runtime.
        expected_keys.add('alembic_version_pkc')
        for actual,wanted in ((keys,expected_keys),(foreign_keys,expected_foreign),(indexes,expected_indexes)):
            if len(actual)!=len(wanted) or set(actual)!=wanted:raise ValueError()
        return {'schema_tables':len(tables),'table_data_entries':len(data),
            'key_constraint_entries':len(keys),'foreign_key_entries':len(foreign_keys),'explicit_index_entries':len(indexes),
            'restored_constraint_definitions':'NOT_TESTED'}
    except Exception:raise OperationFailure('BACKUP_ARCHIVE_CONTENTS_REJECTED',6) from None


def verify_backup(name):
    folder=safe_destination(name,must_exist=True)
    result=validate_manifest(folder)
    versions=tool_versions()
    result.update(validate_toc(run_tool('pg_restore',['--list',str(folder/'archive.dump')])))
    run_tool('pg_restore',['--no-owner','--no-privileges','--file='+os.devnull,str(folder/'archive.dump')])
    # Recheck bytes after offline tool inspection, never silently trust a changed file.
    if validate_manifest(folder)['sha256']!=result['sha256']:raise OperationFailure('BACKUP_CHANGED_DURING_VALIDATION',6)
    return {**result,'archive_readability':'OFFLINE_FULL_READ_PASSED','tools':versions,'restore_executed':False}


def backup_plan(target):
    evidence=inspect_target(target,'database')
    versions=tool_versions()
    return {'database':evidence['database'],'role':evidence['current_role'],'revision':evidence['revision'],
        'schema':'stocktracker','format':'custom','tools':versions,'writes_database':False,
        'execution_policy':'EXPLICIT_CONFIRMED_EMPTY_TEST_ONLY','destination_policy':'IGNORED_PRIVATE_NAMED_DIRECTORY',
        'actual_restore':'ACTUAL_RESTORE_NOT_TESTED','populated_data_completeness':'NOT_TESTED'}


def reject_restore_target(name):
    raise OperationFailure('RESTORE_EXECUTION_UNAVAILABLE',7)


def recovery_plan(target):
    return {**backup_plan(target),'restore_executor':'UNAVAILABLE','scratch_target':'NOT_PROVISIONED_OR_AUTHORIZED',
        'forbidden_restore_targets':['stocktracker_v2','stocktracker_v2_test'],
        'actual_restore':'ACTUAL_RESTORE_NOT_TESTED','rpo_guarantee':None,'rto_guarantee':None}


def create_backup(target,name,*,confirm=False):
    if target.name!='test' or target.purpose!='application' or not confirm:
        raise OperationFailure('EMPTY_TEST_BACKUP_CONFIRMATION_REQUIRED',6)
    folder=safe_destination(name);versions=tool_versions();created=False;successful=False
    try:
        with readonly(target) as session:
            schema=migrations.verify_schema(session.connection())
            # Same snapshot is used for safety checks, contents and schema dump.
            for table in sorted(migrations.TABLES):
                if session.scalar(text('SELECT EXISTS(SELECT 1 FROM stocktracker.'+table+' LIMIT 1)')):
                    raise OperationFailure('BACKUP_REQUIRES_EMPTY_APPLICATION_TABLES',6)
            snapshot=session.scalar(text('SELECT pg_export_snapshot()'))
            ignored=subprocess.run(['git','check-ignore','--quiet','--',str(ARTIFACT_ROOT/'probe')],cwd=ROOT,capture_output=True,timeout=5)
            if ignored.returncode:raise OperationFailure('BACKUP_DESTINATION_NOT_IGNORED',6)
            private_directory(ARTIFACT_ROOT.parent);private_directory(ARTIFACT_ROOT)
            folder.mkdir();created=True;private_directory(folder)
            url=target.settings.url
            escape=lambda value:str(value).replace('\\','\\\\').replace(':','\\:')
            password=url.password
            if any(char in password for char in ('\n','\r','\0')):raise OperationFailure('BACKUP_PRIVATE_AUTHENTICATION_UNSUPPORTED',6)
            passfile=folder/'connection.pgpass'
            with passfile.open('x',encoding='utf-8',newline='\n') as stream:
                stream.write(':'.join(escape(value) for value in (url.host,url.port or 5432,target.database,target.role,password))+'\n')
            env=tool_environment();env.update({'PGPASSFILE':str(passfile),'PGCONNECT_TIMEOUT':'5',
                'PGSSLMODE':url.query.get('sslmode','prefer'),
                'PGOPTIONS':'-c default_transaction_read_only=on -c statement_timeout=10000 -c lock_timeout=2000 -c timezone=UTC'})
            args=['--format=custom','--schema=stocktracker','--no-password','--lock-wait-timeout=5s',
                '--host='+url.host,'--port='+str(url.port or 5432),'--username=stocktracker_app',
                '--dbname=stocktracker_v2_test','--snapshot='+snapshot,'--file='+str(folder/'archive.partial')]
            try:run_tool('pg_dump',args,env=env)
            finally:passfile.unlink(missing_ok=True)
            partial=folder/'archive.partial'
            if not 5<partial.stat().st_size<=MAX_ARCHIVE:raise OperationFailure('BACKUP_SIZE_REJECTED',6)
            partial.rename(folder/'archive.dump')
            archive=folder/'archive.dump'
            with archive.open('rb') as stream:digest=hashlib.file_digest(stream,'sha256').hexdigest()
            manifest={'version':1,'format':'custom','database':target.database,'role':target.role,'schema':'stocktracker',
                'revision':schema['revision'],'tables':sorted(migrations.TABLES|{'alembic_version'}),
                'constraints':schema['constraints'],'non_primary_indexes':schema['indexes_including_unique'],
                'business_rows':0,'dump_version':versions['pg_dump'],'created_at':datetime.now(UTC).isoformat(),
                'size':archive.stat().st_size,'sha256':digest}
            # Validate archive contents/readability before publishing its manifest.
            inventory=validate_toc(run_tool('pg_restore',['--list',str(archive)]))
            run_tool('pg_restore',['--no-owner','--no-privileges','--file='+os.devnull,str(archive)])
            with (folder/'manifest.partial').open('x',encoding='utf-8') as stream:
                json.dump(manifest,stream,sort_keys=True);stream.flush();os.fsync(stream.fileno())
            (folder/'manifest.partial').rename(folder/'manifest.json')
            checked=validate_manifest(folder)
        successful=True
        return {'backup_name':name,'backup_produced':True,**checked,**inventory,
            'archive_readability':'OFFLINE_FULL_READ_PASSED','tools':versions,'restore_executed':False}
    except OperationFailure:raise
    except Exception:raise OperationFailure('BACKUP_NOT_CONFIRMED',6) from None
    finally:
        if created:
            # Remove only known credential/partial artifacts in this newly reserved
            # directory. Never recursively delete or alter an existing destination.
            for leaf in ('connection.pgpass','archive.partial','manifest.partial'):
                (folder/leaf).unlink(missing_ok=True)
            if not successful:(folder/'manifest.json').unlink(missing_ok=True)
