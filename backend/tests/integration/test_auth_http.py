"""Actual loopback HTTP and real server-process restart, isolated test DB only."""
import json
import os
import secrets
import socket
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import uuid4
from contextlib import contextmanager

import pytest
from sqlalchemy import delete, select, update
from backend.app.database import migrations as m
from backend.app.database.models import User
from backend.app.auth.models import AuthSession, PasswordCredential, AuthRateLimit
from backend.app.auth.service import login_keys, rate_key

pytestmark=pytest.mark.db_integration


@contextmanager
def local_server(settings):
    with socket.socket() as listener:
        listener.bind(('127.0.0.1',0))
        port=listener.getsockname()[1]
    environment=os.environ.copy()
    # Runtime child-process configuration, never command arguments or output.
    environment['DATABASE_URL']=settings.url.render_as_string(hide_password=False)
    environment['AUTH_SESSION_SECONDS']='120'
    for key in ('MIGRATION_DATABASE_URL','TEST_MIGRATION_DATABASE_URL','TEST_DATABASE_URL'):
        environment.pop(key,None)
    process=subprocess.Popen([sys.executable,'-m','uvicorn','backend.app.main:app',
        '--host','127.0.0.1','--port',str(port),'--no-proxy-headers','--no-access-log','--log-level','critical'],
        cwd=m.ROOT,env=environment,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    base='http://127.0.0.1:'+str(port)
    try:
        deadline=time.monotonic()+20
        while time.monotonic()<deadline:
            if process.poll() is not None:pytest.fail('Local HTTP server exited before readiness; private output suppressed.',pytrace=False)
            try:
                with urlopen(base+'/health',timeout=1) as response:
                    if response.status==200:break
            except (OSError,URLError):time.sleep(0.1)
        else:pytest.fail('Local HTTP readiness timeout.',pytrace=False)
        yield base
    finally:
        process.terminate()
        try:process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill();process.wait(timeout=5)


def request(base,path,*,method='GET',payload=None,token=None,extra_headers=None):
    headers={'Content-Type':'application/json'} | (extra_headers or {})
    if token is not None:headers['Authorization']='Bearer '+token
    body=None if payload is None else json.dumps(payload).encode()
    try:
        response=urlopen(Request(base+path,data=body,headers=headers,method=method),timeout=15)
    except HTTPError as error:response=error
    with response:
        data=response.read()
        return response.status,(json.loads(data) if data else None),response.headers


def test_real_http_registration_login_identity_logout_and_process_restart(databases):
    email=f'fictional-http-{uuid4().hex}@example.com'
    password=secrets.token_urlsafe(24)
    keys=[rate_key(action,scope,value) for action in ('register','login')
          for scope,value in [('peer','127.0.0.1'),('account',email)]]+[login_keys(email,'127.0.0.1')[1]]
    with databases.application.connect() as c:
        m.assert_identity(c,databases.app_target)
        # Avoid deleting anyone else's pre-existing loopback counters in cleanup.
        assert c.scalar(select(AuthRateLimit.key_digest).where(AuthRateLimit.key_digest.in_(keys))) is None
    try:
        with local_server(databases.app_target.settings) as base:
            assert request(base,'/health')[0]==200
            status,account,headers=request(base,'/api/auth/register',method='POST',payload={'email':email,'password':password})
            assert status==201 and account['role']=='MEMBER' and password not in json.dumps(account)
            status,issued,headers=request(base,'/api/auth/login',method='POST',payload={'email':email,'password':password})
            assert status==200 and headers['Cache-Control']=='no-store'
            token=issued['access_token']
            assert request(base,'/api/auth/me',token=token)[0]==200
            assert request(base,'/api/auth/me',token='A'*43)[0]==401
            assert request(base,'/api/auth/login',method='POST',payload={'email':email,'password':'Wrong fictional password'})[0]==401
            with databases.application.begin() as c:
                c.execute(update(AuthRateLimit).where(AuthRateLimit.key_digest==rate_key('login','peer','127.0.0.1')).values(attempts=30))
            assert request(base,'/api/auth/login',method='POST',payload={'email':email,'password':password},
                extra_headers={'X-Forwarded-For':'198.51.100.99'})[0]==429
        # A fresh OS process uses persisted sessions, not app-state memory.
        with local_server(databases.app_target.settings) as base:
            assert request(base,'/api/auth/me',token=token)[0]==200
            assert request(base,'/api/auth/logout',method='POST',token=token)[0]==204
        with local_server(databases.app_target.settings) as base:
            assert request(base,'/api/auth/me',token=token)[0]==401
            assert request(base,'/api/auth/logout',method='POST',token=token)[0]==401
    finally:
        with databases.application.begin() as c:
            m.assert_identity(c,databases.app_target)
            ids=select(User.id).where(User.email==email)
            c.execute(delete(AuthSession).where(AuthSession.user_id.in_(ids)))
            c.execute(delete(PasswordCredential).where(PasswordCredential.user_id.in_(ids)))
            c.execute(delete(User).where(User.email==email))
            c.execute(delete(AuthRateLimit).where(AuthRateLimit.key_digest.in_(keys)))
