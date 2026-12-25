"""Real auth HTTP/database operations, only on the guarded isolated test database."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import timedelta
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.database.models import User, AccountStatus
from backend.app.auth.models import AuthSession, PasswordCredential, AuthRateLimit
from backend.app.auth.security import token_digest

pytestmark=pytest.mark.db_integration
PASSWORD='Fictional test password 42!'


@dataclass(repr=False)
class Harness:
    client: object
    app: object
    email: str
    peer: str
    databases: object

    def signup(self,**extra):
        return self.client.post('/api/auth/register',json={'email':self.email,'password':PASSWORD}|extra)

    def login(self,**extra):
        return self.client.post('/api/auth/login',json={'email':self.email,'password':PASSWORD}|extra)

    def bearer(self):
        response=self.login()
        assert response.status_code==200
        return {'Authorization':'Bearer '+response.json()['access_token']}


@pytest.fixture
def api(databases):
    from backend.app.main import create_app
    from backend.app.auth.config import AuthSettings
    from backend.app.auth.service import login_keys, rate_key
    email=f'fictional-{uuid4().hex}@example.com'
    peer=f'fictional-peer-{uuid4().hex}'
    app=create_app(database_settings=databases.app_target.settings,auth_settings=AuthSettings(120))
    with TestClient(app,client=(peer,50000)) as client:
        try:yield Harness(client,app,email,peer,databases)
        finally:
            # Known fictional identities only. Never truncate/reset or touch development.
            with databases.application.begin() as connection:
                from backend.app.database.migrations import assert_identity
                assert_identity(connection,databases.app_target)
                ids=select(User.id).where(User.email==email)
                connection.execute(delete(AuthSession).where(AuthSession.user_id.in_(ids)))
                connection.execute(delete(PasswordCredential).where(PasswordCredential.user_id.in_(ids)))
                connection.execute(delete(User).where(User.email==email))
                keys=[rate_key(action,scope,value) for action in ('register','login')
                    for scope,value in [('peer',peer),('account',email),('account','unknown-'+email)]]
                keys+=[login_keys(address,peer)[1] for address in (email,'unknown-'+email)]
                connection.execute(delete(AuthRateLimit).where(AuthRateLimit.key_digest.in_(keys)))


def test_register_stores_only_argon2id_and_safe_member_response(api):
    response=api.signup()
    assert response.status_code==201
    data=response.json()
    assert set(data)=={'id','email','role','status','created_at'}
    assert data['role']=='MEMBER' and data['status']=='ACTIVE'
    assert PASSWORD not in response.text and 'hash' not in response.text
    with Session(api.databases.application) as session:
        credential=session.get(PasswordCredential,data['id'])
        assert credential.password_hash.startswith('$argon2id$') and PASSWORD not in credential.password_hash


def test_normalized_duplicate_is_409_and_has_one_complete_pair(api):
    assert api.signup(email=' '+api.email.upper()+' ').status_code==201
    assert api.signup().status_code==409
    with Session(api.databases.application) as session:
        assert session.scalar(select(func.count()).select_from(User).where(User.email==api.email))==1
        assert session.scalar(select(func.count()).select_from(PasswordCredential).join(User).where(User.email==api.email))==1


def test_login_persists_only_digest_with_configured_utc_expiry(api):
    api.signup();response=api.login()
    assert response.status_code==200 and response.headers['cache-control']=='no-store'
    data=response.json();token=data['access_token']
    assert set(data)=={'access_token','token_type','expires_at'} and data['token_type']=='bearer'
    with Session(api.databases.application) as session:
        row=session.scalar(select(AuthSession).where(AuthSession.token_digest==token_digest(token)))
        assert row is not None and row.token_digest!=token
        assert (row.expires_at-row.created_at).total_seconds()==120
        assert row.created_at.utcoffset()==timedelta(0)
    me=api.client.get('/api/auth/me',headers={'Authorization':'Bearer '+token})
    assert me.status_code==200 and me.json()['email']==api.email
    assert token not in me.text and 'digest' not in me.text and 'password' not in me.text


def test_unknown_and_wrong_password_have_identical_generic_failure(api):
    api.signup()
    wrong=api.login(password='Wrong fictional password')
    unknown=api.login(email='unknown-'+api.email)
    assert wrong.status_code==unknown.status_code==401
    assert wrong.json()==unknown.json()=={'detail':'Invalid email or password.'}
    with Session(api.databases.application) as session:
        assert session.scalar(select(func.count()).select_from(AuthSession).join(User).where(User.email==api.email))==0


@pytest.mark.parametrize('payload',[{'role':'ADMIN'},{'status':'ACTIVE'},{'password':'short'},
    {'email':'broken'},{'password':' '*15},{'password':'x'*129}])
def test_signup_rejects_bad_input_without_secret_echo_or_writes(api,payload):
    response=api.signup(**payload)
    assert response.status_code==422
    assert PASSWORD not in response.text and 'input' not in response.text
    with Session(api.databases.application) as session:
        assert session.scalar(select(func.count()).select_from(User).where(User.email==api.email))==0


@pytest.mark.parametrize('state',['expired','revoked','disabled','unknown'])
def test_protected_routes_reject_invalid_session_states(api,state):
    api.signup();headers=api.bearer()
    with api.databases.application.begin() as c:
        if state=='expired':
            c.execute(update(AuthSession).where(AuthSession.user_id.in_(select(User.id).where(User.email==api.email)))
                .values(created_at=func.now()-text("interval '3 hours'"),expires_at=func.now()-text("interval '1 hour'")))
        elif state=='revoked':
            c.execute(update(AuthSession).where(AuthSession.user_id.in_(select(User.id).where(User.email==api.email))).values(revoked_at=func.now()))
        elif state=='disabled':c.execute(update(User).where(User.email==api.email).values(status=AccountStatus.DISABLED))
        else:headers={'Authorization':'Bearer '+'A'*43}
    assert api.client.get('/api/auth/me',headers=headers).status_code==401
    assert api.client.post('/api/auth/logout',headers=headers).status_code==401


def test_disabled_account_cannot_login(api):
    api.signup()
    with api.databases.application.begin() as c:c.execute(update(User).where(User.email==api.email).values(status=AccountStatus.DISABLED))
    assert api.login().json()=={'detail':'Invalid email or password.'}
    assert api.login().status_code==401


def test_logout_revokes_only_current_session_and_is_persistent_across_new_apps(api):
    from backend.app.main import create_app
    api.signup();first=api.bearer();second=api.bearer()
    with TestClient(create_app(database_settings=api.databases.app_target.settings)) as restarted:
        assert restarted.get('/api/auth/me',headers=first).status_code==200
    assert api.client.post('/api/auth/logout',headers=first).status_code==204
    assert api.client.post('/api/auth/logout',headers=first).status_code==401
    with TestClient(create_app(database_settings=api.databases.app_target.settings)) as restarted:
        assert restarted.get('/api/auth/me',headers=first).status_code==401
        assert restarted.get('/api/auth/me',headers=second).status_code==200


def test_failed_credential_insert_rolls_back_user_atomically(api,monkeypatch):
    from backend.app.auth import service
    monkeypatch.setattr(service,'hash_password',lambda password:'deliberately invalid hash')
    response=api.signup()
    assert response.status_code==503 and PASSWORD not in response.text
    with Session(api.databases.application) as session:
        assert session.scalar(select(func.count()).select_from(User).where(User.email==api.email))==0


def test_concurrent_duplicate_registrations_have_one_winner(api):
    def register(_):return api.signup().status_code
    with ThreadPoolExecutor(max_workers=2) as pool:statuses=sorted(pool.map(register,range(2)))
    assert statuses==[201,409]
    with Session(api.databases.application) as session:
        assert session.scalar(select(func.count()).select_from(PasswordCredential).join(User).where(User.email==api.email))==1


def test_account_throttle_survives_new_app_and_unknown_account_is_limited(api):
    from backend.app.main import create_app
    for _ in range(5):assert api.login(email='unknown-'+api.email).status_code==401
    with TestClient(create_app(database_settings=api.databases.app_target.settings),client=(api.peer,50001)) as restarted:
        response=restarted.post('/api/auth/login',json={'email':'unknown-'+api.email,'password':PASSWORD})
        assert response.status_code==429 and int(response.headers['retry-after'])>0


def test_concurrent_throttle_reservations_cannot_exceed_limit(api):
    from backend.app.auth.service import AuthService, AuthFailure
    from backend.app.auth.config import AuthSettings
    service=AuthService(lambda:api.databases.application,lambda:AuthSettings())
    def reserve(_):
        try:service.reserve(api.email,api.peer,'login');return 200
        except AuthFailure as error:return error.status
    with ThreadPoolExecutor(max_workers=8) as pool:statuses=list(pool.map(reserve,range(8)))
    assert statuses.count(200)==5 and statuses.count(429)==3


def test_throttle_window_expiry_allows_attempts_again(api):
    for _ in range(5):assert api.login().status_code==401
    assert api.login().status_code==429
    from backend.app.auth.service import login_keys, rate_key
    with api.databases.application.begin() as c:
        c.execute(update(AuthRateLimit).where(AuthRateLimit.key_digest.in_([
            *login_keys(api.email,api.peer),rate_key('login','peer',api.peer)]))
            .values(window_started_at=func.now()-text("interval '16 minutes'")))
    assert api.login().status_code==401


@pytest.mark.parametrize('bad',[{'token_digest':'plaintext'},
    {'expires_at':None},{'revoked_at':'before'}, {'user_id':uuid4()}])
def test_real_session_constraints_reject_invalid_records(api,bad):
    api.signup()
    with Session(api.databases.application) as session:
        user=session.scalar(select(User).where(User.email==api.email))
        from datetime import datetime,UTC
        now=datetime.now(UTC)
        values={'user_id':user.id,'token_digest':'b'*64,'created_at':now,'expires_at':now+timedelta(hours=1)}|bad
        if bad.get('revoked_at')=='before':values['revoked_at']=now-timedelta(seconds=1)
        with pytest.raises(IntegrityError):
            session.add(AuthSession(**values));session.flush()
        session.rollback()


def test_api_logging_does_not_include_credentials_or_tokens(api,caplog):
    import logging
    caplog.set_level(logging.DEBUG,logger='sqlalchemy')
    api.signup();response=api.login()
    token=response.json()['access_token']
    api.client.get('/api/auth/me',headers={'Authorization':'Bearer '+token})
    assert PASSWORD not in caplog.text and token not in caplog.text
    assert token_digest(token) not in caplog.text


def test_peer_limit_cannot_be_bypassed_by_forwarded_header(api):
    from backend.app.auth.service import rate_key
    with api.databases.application.begin() as c:
        c.execute(AuthRateLimit.__table__.insert().values(key_digest=rate_key('login','peer',api.peer),
            window_started_at=func.now(),attempts=30))
    response=api.client.post('/api/auth/login',json={'email':api.email,'password':PASSWORD},
        headers={'X-Forwarded-For':'198.51.100.99'})
    assert response.status_code==429


def test_registration_attempts_are_also_persistently_limited(api):
    assert api.signup().status_code==201
    assert api.signup().status_code==409
    assert api.signup().status_code==409
    assert api.signup().status_code==429


def test_concurrent_logout_has_one_success_and_one_denial(api):
    api.signup();headers=api.bearer()
    def logout(_):return api.client.post('/api/auth/logout',headers=headers).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:results=sorted(pool.map(logout,range(2)))
    assert results==[204,401]


def test_corrupt_credential_does_not_leak_or_issue_session(api):
    api.signup()
    with api.databases.application.begin() as c:
        c.execute(update(PasswordCredential).where(PasswordCredential.user_id.in_(select(User.id).where(User.email==api.email)))
            .values(password_hash='$argon2id$'+'corrupt'*10))
    response=api.login()
    assert response.status_code==401 and response.json()=={'detail':'Invalid email or password.'}


def test_successful_login_does_not_clear_prior_attempts(api):
    api.signup()
    for _ in range(4):assert api.login(password='Wrong fictional password').status_code==401
    assert api.login().status_code==200
    assert api.login().status_code==429
