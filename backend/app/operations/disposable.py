"""Fresh isolated PostgreSQL cluster capabilities. Never controls the installed service."""
from contextlib import contextmanager
from pathlib import Path
import os
import re
import secrets
import socket
import subprocess
from uuid import uuid4
import psycopg
from psycopg import sql
from .backup import TOOLS,no_indirection,private_directory,tool_environment
from .diagnostics import OperationFailure
from ..observations.config import ROOT


def reject_target(database,port,source_port):
    if (not isinstance(database,str) or not re.fullmatch(r'stocktracker_recovery_[a-f0-9]{12}_(ok|deny|interrupt)',database)
            or type(port) is not int or not 49152<=port<=65535 or port==source_port):
        raise OperationFailure('DISPOSABLE_TARGET_REJECTED',7)


def cluster_environment():
    # initdb launches postgres internally on Windows and needs these two values.
    # Never inherit arbitrary PATH, shell, libpq routing or provider credentials.
    env=tool_environment();system=Path(env.get('SystemRoot','C:/Windows'))/'System32'
    env.update(PATH=str(TOOLS)+';'+str(system),COMSPEC=str(system/'cmd.exe'))
    return env


def tool(name,args,*,env=None,timeout=60,expected_failure=False,diagnostic=None):
    if name not in {'initdb','pg_ctl','pg_dump','pg_restore','psql'}:
        raise OperationFailure('RECOVERY_TOOL_REJECTED',7)
    executable=no_indirection(TOOLS/(name+'.exe'))
    if not executable.is_file():raise OperationFailure('RECOVERY_TOOL_UNAVAILABLE',7)
    try:
        common=dict(env=env or cluster_environment(),timeout=timeout,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0),check=False)
        if name=='pg_ctl':
            # A detached Windows postmaster can retain captured pipe handles.
            # Regular protected files let the controller return independently.
            if diagnostic is None:raise OperationFailure('PRIVATE_CONTROL_LOG_REQUIRED',7)
            with no_indirection(diagnostic).open('xb') as output:
                native=subprocess.run([str(executable),*args],stdout=output,stderr=subprocess.STDOUT,**common)
            result=subprocess.CompletedProcess(native.args,native.returncode,b'',b'')
        else:result=subprocess.run([str(executable),*args],capture_output=True,**common)
        if diagnostic is not None and name!='pg_ctl':
            with no_indirection(diagnostic).open('xb') as f:f.write(result.stdout[:1048576]+result.stderr[:1048576])
        if len(result.stdout)>1024*1024 or len(result.stderr)>1024*1024:raise ValueError()
        if expected_failure:
            if result.returncode==0:raise ValueError()
        elif result.returncode or (name in {'pg_dump','pg_restore'} and result.stderr):raise ValueError()
        return result
    except Exception:raise OperationFailure('RECOVERY_TOOL_FAILED_OR_INTERRUPTED',7) from None


@contextmanager
def private_auth(folder,*,host,port,database,role,password,readonly=False,sslmode='prefer'):
    """Ephemeral libpq passfile, never password argv, URLs or inherited routing."""
    path=no_indirection(folder/('auth-'+uuid4().hex+'.pgpass'))
    if any(ch in password for ch in '\r\n\0'):raise OperationFailure('PRIVATE_AUTH_REJECTED',7)
    escape=lambda v:str(v).replace('\\','\\\\').replace(':','\\:')
    try:
        with path.open('x',encoding='utf-8',newline='\n') as stream:
            stream.write(':'.join(escape(v) for v in (host,port,database,role,password))+'\n')
        env=cluster_environment();env.update(PGPASSFILE=str(path),PGCONNECT_TIMEOUT='5',PGSSLMODE=sslmode,
            PGAPPNAME='stocktracker_recovery_drill',PGOPTIONS='-c timezone=UTC -c statement_timeout=30000 -c lock_timeout=5000'+(' -c default_transaction_read_only=on' if readonly else ''))
        yield env
    finally:path.unlink(missing_ok=True)


class DisposableCluster:
    """Mint targets only after initializing a new, password-protected private cluster."""
    def __init__(self,folder,source_port):
        self.folder=no_indirection(folder);self.data=self.folder/'cluster';self.source_port=source_port
        if self.folder.parent!=no_indirection(ROOT/'.local-operations/recovery'):
            raise OperationFailure('DISPOSABLE_DIRECTORY_REJECTED',7)
        self.databases=set();self.port=None;self.started=False;self.stopped=False;self.owned=False
        self.suffix=uuid4().hex[:12];self.passwords={r:secrets.token_urlsafe(40) for r in ('stocktracker_drill_admin','stocktracker_migrator','stocktracker_app')}

    def __enter__(self):
        if self.data.exists():raise OperationFailure('DISPOSABLE_CLUSTER_OVERWRITE_REJECTED',7)
        with socket.socket() as probe:
            probe.bind(('127.0.0.1',0));self.port=probe.getsockname()[1]
        # Windows ephemeral ports normally use this range; do not silently lower it.
        reject_target('stocktracker_recovery_'+self.suffix+'_ok',self.port,self.source_port)
        pw=self.folder/'bootstrap-password.partial'
        try:
            with pw.open('x',encoding='utf-8') as stream:stream.write(self.passwords['stocktracker_drill_admin']+'\n')
            tool('initdb',['-D',str(self.data),'--username=stocktracker_drill_admin','--pwfile='+str(pw),
                '--auth=scram-sha-256','--encoding=UTF8','--no-locale'],timeout=60,diagnostic=self.folder/'initialization-private.log')
            self.owned=True
            with (self.data/'postgresql.conf').open('a',encoding='utf-8') as stream:
                stream.write("\nlisten_addresses='127.0.0.1'\nport="+str(self.port)+"\nssl=off\nlogging_collector=off\nlog_statement='none'\nshared_buffers='16MB'\nmax_connections=20\n")
            tool('pg_ctl',['-D',str(self.data),'-l',str(self.folder/'postgres-private.log'),'-w','-t','20','start'],timeout=30,diagnostic=self.folder/'control-start-private.log')
            self.started=True
            with self.connect('postgres','stocktracker_drill_admin',bootstrap=True) as c:
                actual=Path(c.execute('SHOW data_directory').fetchone()[0]).resolve()
                if actual!=self.data.resolve():raise OperationFailure('DISPOSABLE_CLUSTER_IDENTITY_REJECTED',7)
                self.system_id=str(c.execute('SELECT system_identifier FROM pg_control_system()').fetchone()[0])
                for role in ('stocktracker_migrator','stocktracker_app'):
                    c.execute(sql.SQL('CREATE ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS PASSWORD {}').format(sql.Identifier(role),sql.Literal(self.passwords[role])))
                # Identity placeholder for a reviewed legacy default ACL only.
                # It cannot log in and confers no membership/admin rights.
                c.execute('CREATE ROLE postgres NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS')
            return self
        except BaseException:
            self.stop();raise
        finally:pw.unlink(missing_ok=True)

    def __exit__(self,*args):self.stop()

    def stop(self):
        if not self.owned:return
        if (self.data/'postmaster.pid').is_file():
            tool('pg_ctl',['-D',str(self.data),'-m','fast','-w','-t','20','stop'],timeout=30,diagnostic=self.folder/'control-stop-private.log')
        self.stopped=not (self.data/'postmaster.pid').exists()
        if not self.stopped:raise OperationFailure('DISPOSABLE_STOP_UNCONFIRMED',7)

    def guard(self,database):
        reject_target(database,self.port,self.source_port)
        if not self.started or database not in self.databases:raise OperationFailure('UNMINTED_RESTORE_TARGET',7)

    def connect(self,database,role,*,bootstrap=False):
        if not bootstrap:self.guard(database)
        elif database!='postgres' or role!='stocktracker_drill_admin' or not self.started:
            raise OperationFailure('BOOTSTRAP_TARGET_REJECTED',7)
        if role not in self.passwords:raise OperationFailure('DISPOSABLE_ROLE_REJECTED',7)
        try:
            c=psycopg.connect(host='127.0.0.1',hostaddr='127.0.0.1',port=self.port,dbname=database,user=role,
                password=self.passwords[role],sslmode='disable',connect_timeout=5,autocommit=True,
                options='-c timezone=UTC -c statement_timeout=30000',application_name='stocktracker_disposable_check')
            identity=c.execute('SELECT current_database(),current_user,session_user,inet_server_port()').fetchone()
            if identity!=(database,role,role,self.port):c.close();raise ValueError()
            return c
        except Exception:raise OperationFailure('DISPOSABLE_AUTHENTICATION_REJECTED',7) from None

    def create_database(self,kind,locale):
        name='stocktracker_recovery_'+self.suffix+'_'+kind
        reject_target(name,self.port,self.source_port)
        if name in self.databases:raise OperationFailure('RESTORE_TARGET_REUSE_REJECTED',7)
        if locale['provider']!='c' or locale['encoding']!='UTF8':raise OperationFailure('SOURCE_LOCALE_UNSUPPORTED',7)
        with self.connect('postgres','stocktracker_drill_admin',bootstrap=True) as c:
            c.execute(sql.SQL('CREATE DATABASE {} TEMPLATE template0 ENCODING {} LC_COLLATE {} LC_CTYPE {} LOCALE_PROVIDER libc').format(
                sql.Identifier(name),sql.Literal(locale['encoding']),sql.Literal(locale['collate']),sql.Literal(locale['ctype'])))
            c.execute(sql.SQL('REVOKE ALL ON DATABASE {} FROM PUBLIC').format(sql.Identifier(name)))
            c.execute(sql.SQL('GRANT CONNECT ON DATABASE {} TO stocktracker_migrator,stocktracker_app').format(sql.Identifier(name)))
            c.execute(sql.SQL('GRANT CREATE ON DATABASE {} TO stocktracker_migrator').format(sql.Identifier(name)))
        self.databases.add(name)
        with self.connect(name,'stocktracker_drill_admin') as c:c.execute('REVOKE ALL ON SCHEMA public FROM PUBLIC')
        return name

    def seal(self,database):
        with self.connect(database,'stocktracker_drill_admin') as c:
            c.execute(sql.SQL('REVOKE CREATE ON DATABASE {} FROM stocktracker_migrator').format(sql.Identifier(database)))

    def args(self,database,role):
        self.guard(database)
        if role not in {'stocktracker_app','stocktracker_migrator'}:raise OperationFailure('RESTORE_ROLE_REJECTED',7)
        return ['--host=127.0.0.1','--port='+str(self.port),'--username='+role,'--dbname='+database,'--no-password']

    def environment(self,database,role):
        self.guard(database)
        return private_auth(self.folder,host='127.0.0.1',port=self.port,database=database,role=role,password=self.passwords[role])
