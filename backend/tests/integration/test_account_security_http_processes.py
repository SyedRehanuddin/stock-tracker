"""Actual loopback HTTP, server restart and killed account-mutation rollback."""
import os
import subprocess
import sys
import time
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from backend.app.auth.models import AuthSession, PasswordCredential
from backend.app.auth.security import verify_password
from backend.app.database.models import User
from backend.tests.integration.accounts import NEW_PASSWORD, PASSWORD, account  # noqa: F401
from backend.tests.integration.test_auth_http import local_server, request

pytestmark = pytest.mark.db_integration
GUARD = """
import socket,smtplib,urllib.request,http.client
def denied(*args,**kwargs):raise AssertionError('Forbidden outbound I/O')
socket.getaddrinfo=denied
socket.create_connection=denied
socket.socket.connect=denied
smtplib.SMTP=denied
smtplib.SMTP_SSL=denied
urllib.request.urlopen=denied
http.client.HTTPConnection.connect=denied
"""


def test_actual_http_sessions_password_logout_all_and_deletion_survive_server_restarts(account):
    w = account
    email = w.email()
    with local_server(w.databases.app_target.settings) as base:
        status, page, headers = request(base, '/api/auth/sessions', token=w.tokens[0])
        assert status == 200 and len(page['items']) == 1 and headers['Cache-Control'] == 'no-store'
        status, issued, _ = request(base, '/api/auth/login', method='POST', payload={'email': email, 'password': PASSWORD})
        assert status == 200
        second_token = issued['access_token']
        second_id = next(i['id'] for i in request(base, '/api/auth/sessions', token=second_token)[1]['items'] if i['current'])
        assert request(base, '/api/auth/sessions/'+second_id, method='DELETE', token=w.tokens[0])[0] == 204
        assert request(base, '/api/auth/me', token=second_token)[0] == 401
        status, body, headers = request(base, '/api/auth/change-password', method='POST', token=w.tokens[0],
                                       payload={'current_password': PASSWORD, 'new_password': NEW_PASSWORD})
        assert status == 204 and body is None and headers['Cache-Control'] == 'no-store'
        assert request(base, '/api/auth/me', token=w.tokens[0])[0] == 401
    with local_server(w.databases.app_target.settings) as base:
        assert request(base, '/api/auth/me', token=w.tokens[0])[0] == 401
        assert request(base, '/api/auth/login', method='POST', payload={'email': email, 'password': PASSWORD})[0] == 401
        status, issued, _ = request(base, '/api/auth/login', method='POST', payload={'email': email, 'password': NEW_PASSWORD})
        assert status == 200
        token = issued['access_token']
        assert request(base, '/api/auth/logout-all', method='POST', token=token, payload={'current_password': NEW_PASSWORD})[0] == 204
        assert request(base, '/api/auth/me', token=token)[0] == 401
        status, issued, _ = request(base, '/api/auth/login', method='POST', payload={'email': email, 'password': NEW_PASSWORD})
        assert status == 200
        token = issued['access_token']
    with local_server(w.databases.app_target.settings) as base:
        assert request(base, '/api/auth/sessions', token=token)[0] == 200
        assert request(base, '/api/auth/delete-account', method='POST', token=token,
                       payload={'current_password': NEW_PASSWORD, 'confirmation': 'DELETE'})[0] == 204
        assert request(base, '/api/auth/me', token=token)[0] == 401
        assert request(base, '/api/auth/me', token=w.tokens[1])[0] == 200
        assert request(base, '/health')[0] == 200


@pytest.mark.parametrize('action', ['change-password', 'logout-all'])
def test_killed_process_before_security_commit_has_no_partial_invalidation(account, tmp_path, action):
    w = account
    ready = tmp_path/'fictional-account-uncommitted'
    code = GUARD + '''
import os,time
from pathlib import Path
from sqlalchemy import event
from sqlalchemy.engine import Engine
from backend.app.database import migrations as m
from backend.app.database.session import build_engine
from backend.app.auth.service import AuthService
from backend.app.auth.config import AuthSettings
from backend.app.auth.account import AccountSecurityService
from backend.app.auth.schemas import ReauthenticateInput,PasswordChangeInput
target=m.load_target('test','application',env_file=m.ROOT/'.env')
engine=build_engine(target.settings)
with engine.connect() as c:m.assert_permissions(c,target)
auth=AuthService(lambda:engine,lambda:AuthSettings())
def pause(c,cursor,sql,params,context,many):
    table={'logout-all':'auth_sessions','change-password':'password_credentials'}[os.environ['FICTIONAL_ACCOUNT_ACTION']]
    if sql.startswith('UPDATE stocktracker.'+table):
        Path(os.environ['FICTIONAL_ACCOUNT_READY']).write_text('uncommitted',encoding='utf-8')
        time.sleep(60)
event.listen(Engine,'after_cursor_execute',pause)
action=os.environ['FICTIONAL_ACCOUNT_ACTION']
data={'current_password':os.environ['FICTIONAL_ACCOUNT_PASSWORD']}
if action=='change-password':
    data['new_password']=os.environ['FICTIONAL_ACCOUNT_NEW_PASSWORD'];payload=PasswordChangeInput(**data)
else:payload=ReauthenticateInput(**data)
getattr(AccountSecurityService(auth),action.replace('-','_'))(os.environ['FICTIONAL_ACCOUNT_TOKEN'],payload,'testclient')
'''
    environment = os.environ.copy()
    environment.update(FICTIONAL_ACCOUNT_READY=str(ready), FICTIONAL_ACCOUNT_ACTION=action,
                       FICTIONAL_ACCOUNT_PASSWORD=PASSWORD, FICTIONAL_ACCOUNT_NEW_PASSWORD=NEW_PASSWORD,
                       FICTIONAL_ACCOUNT_TOKEN=w.tokens[0])
    child = subprocess.Popen([sys.executable, '-u', '-c', code], env=environment,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        deadline = time.monotonic()+20
        while not ready.exists() and child.poll() is None and time.monotonic() < deadline:
            time.sleep(.02)
        assert ready.exists(), 'Fictional account process did not reach the uncommitted boundary; private output withheld.'
        child.kill(); child.wait(timeout=5)
    finally:
        if child.poll() is None: child.kill(); child.wait(timeout=5)
    with local_server(w.databases.app_target.settings) as base:
        assert request(base, '/api/auth/me', token=w.tokens[0])[0] == 200
    with Session(w.databases.application) as session:
        assert session.get(User, w.users[0]).status.value == 'ACTIVE'
        assert verify_password(session.get(PasswordCredential, w.users[0]).password_hash, PASSWORD)
        assert all(r.revoked_at is None for r in session.scalars(select(AuthSession).where(AuthSession.user_id == w.users[0])))
