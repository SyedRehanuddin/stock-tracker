"""Browser-cookie authentication against only the guarded isolated PostgreSQL DB."""
from contextlib import ExitStack
from dataclasses import dataclass, field
from datetime import timedelta
from uuid import UUID, uuid4
import secrets
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.orm import Session
from backend.app.auth.config import AuthSettings
from backend.app.auth.models import AuthSession, AuthRateLimit, PasswordCredential
from backend.app.auth.security import token_digest
from backend.app.auth.service import login_keys, rate_key
from backend.app.tracker.models import TrackerUsage
from backend.app.browser.config import BrowserSettings
from backend.app.browser.security import SESSION_COOKIE, PREAUTH_COOKIE
from backend.app.database import migrations as migrations
from backend.app.database.models import (User, UserSettings, UserSubscription, Product,
    NotificationOutbox, AccountRole, AccountStatus, TelegramLinkChallenge)
from backend.app.main import create_app

pytestmark = pytest.mark.db_integration
ORIGIN = 'https://localhost:5173'
PASSWORD = 'Fictional browser test password 42!'


@dataclass(repr=False)
class BrowserHarness:
    databases: object
    app: object
    clients: list
    emails: list
    peers: list
    users: list = field(default_factory=list)
    initial_products: set = field(default_factory=set)

    def csrf(self, who=0):
        response = self.clients[who].get('/api/browser/auth/csrf', headers={
            'Origin': ORIGIN, 'X-StockTracker-CSRF': 'bootstrap', 'Sec-Fetch-Site': 'same-origin'})
        assert response.status_code == 200
        return response.json()['csrf_token']

    def headers(self, who=0, csrf=None):
        return {'Origin': ORIGIN, 'Content-Type': 'application/json',
                'X-CSRF-Token': self.csrf(who) if csrf is None else csrf}

    def signup(self, who=0):
        response = self.clients[who].post('/api/browser/auth/register', headers=self.headers(who),
            json={'email': self.emails[who], 'password': PASSWORD})
        if response.status_code == 201: self.users.append(UUID(response.json()['id']))
        return response

    def login(self, who=0, **kwargs):
        return self.clients[who].post('/api/browser/auth/login', headers=self.headers(who),
            json={'email': self.emails[who], 'password': PASSWORD} | kwargs)

    def call(self, method, path, who=0, **kwargs):
        headers = self.headers(who) if method.upper() in {'POST', 'PATCH', 'PUT', 'DELETE'} else {}
        return self.clients[who].request(method, path, headers=headers, **kwargs)

    def token(self, who=0):
        return self.clients[who].cookies.get(SESSION_COOKIE)


@pytest.fixture
def browser_db(databases):
    suffix = uuid4().hex
    emails = [f'fictional-browser-{suffix}-{i}@example.com' for i in range(2)]
    peers = [f'fictional-browser-peer-{suffix}-{i}' for i in range(2)]
    app = create_app(database_settings=databases.app_target.settings,
        auth_settings=AuthSettings(120), browser_settings=BrowserSettings(ORIGIN, secrets.token_bytes(64)))
    with databases.application.connect() as connection:
        migrations.assert_identity(connection, databases.app_target)
        initial_products = set(connection.scalars(select(Product.id)))
    with ExitStack() as stack:
        clients = [stack.enter_context(TestClient(app, base_url=ORIGIN, client=(peer, 50000))) for peer in peers]
        harness = BrowserHarness(databases, app, clients, emails, peers, initial_products=initial_products)
        try:
            yield harness
        finally:
            with databases.application.begin() as connection:
                migrations.assert_identity(connection, databases.app_target)
                users = select(User.id).where(User.email.in_(emails))
                owned_products = set(connection.scalars(select(UserSubscription.product_id)
                    .where(UserSubscription.user_id.in_(users)))) - initial_products
                subscriptions = select(UserSubscription.id).where(UserSubscription.user_id.in_(users))
                connection.execute(delete(NotificationOutbox).where(
                    NotificationOutbox.recipient_id.in_(users) | NotificationOutbox.subscription_id.in_(subscriptions)))
                connection.execute(delete(TelegramLinkChallenge).where(TelegramLinkChallenge.user_id.in_(users)))
                connection.execute(delete(UserSubscription).where(UserSubscription.user_id.in_(users)))
                connection.execute(delete(UserSettings).where(UserSettings.user_id.in_(users)))
                connection.execute(delete(AuthSession).where(AuthSession.user_id.in_(users)))
                connection.execute(delete(PasswordCredential).where(PasswordCredential.user_id.in_(users)))
                connection.execute(delete(User).where(User.email.in_(emails)))
                for product_id in owned_products:
                    connection.execute(delete(Product).where(Product.id == product_id,
                        ~select(UserSubscription.id).where(UserSubscription.product_id == Product.id).exists()))
                keys = [rate_key(action, scope, value) for action in ('register', 'login', 'reauth')
                    for scope, value in ([('account', email) for email in emails] + [('peer', peer) for peer in peers]
                        + [('account', str(user)) for user in harness.users])]
                keys += [login_keys(email, peer)[1] for email in emails for peer in peers]
                connection.execute(delete(AuthRateLimit).where(AuthRateLimit.key_digest.in_(keys)))
                connection.execute(delete(TrackerUsage).where(TrackerUsage.name.like('accounts:%')))


def test_browser_register_login_identity_logout_and_durable_replay(browser_db):
    b = browser_db
    registered = b.signup()
    assert registered.status_code == 201 and SESSION_COOKIE not in registered.headers.get('set-cookie', '')
    response = b.login()
    assert response.status_code == 200 and response.json()['email'] == b.emails[0]
    assert set(response.json()) == {'id', 'email', 'role', 'status', 'created_at'}
    token = b.token()
    assert token and token not in response.text and PASSWORD not in response.text
    assert PREAUTH_COOKIE not in b.clients[0].cookies
    with Session(b.databases.application) as session:
        row = session.scalar(select(AuthSession).where(AuthSession.token_digest == token_digest(token)))
        assert row is not None and row.token_digest != token
        assert (row.expires_at - row.created_at).total_seconds() == 120
    assert b.call('GET', '/api/auth/me').json()['id'] == str(b.users[0])
    logout = b.call('POST', '/api/browser/auth/logout')
    assert logout.status_code == 204 and SESSION_COOKIE not in b.clients[0].cookies
    with TestClient(b.app, base_url=ORIGIN) as restarted:
        assert restarted.get('/api/auth/me', headers={'Cookie': SESSION_COOKIE + '=' + token}).status_code == 401


def test_browser_rotation_revokes_previous_session_and_rejects_csrf_replay(browser_db):
    b = browser_db
    assert b.signup().status_code == 201 and b.login().status_code == 200
    old_token, old_csrf = b.token(), b.csrf()
    assert b.login().status_code == 200
    new_token = b.token()
    assert old_token != new_token
    replay = b.clients[0].post('/api/browser/auth/logout', headers=b.headers(csrf=old_csrf))
    assert replay.status_code == 403 and b.call('GET', '/api/auth/me').status_code == 200
    with Session(b.databases.application) as session:
        rows = session.scalars(select(AuthSession).where(AuthSession.user_id == b.users[0])).all()
        assert len(rows) == 2
        assert next(row for row in rows if row.token_digest == token_digest(old_token)).revoked_at is not None
        assert next(row for row in rows if row.token_digest == token_digest(new_token)).revoked_at is None
    with TestClient(b.app, base_url=ORIGIN) as restarted:
        assert restarted.get('/api/auth/me', headers={'Cookie': SESSION_COOKIE + '=' + old_token}).status_code == 401
        assert restarted.get('/api/auth/me', headers={'Cookie': SESSION_COOKIE + '=' + new_token}).status_code == 200


def test_failed_browser_rotation_rolls_back_revocation_and_new_session(browser_db, monkeypatch):
    from backend.app.auth import service
    b = browser_db
    assert b.signup().status_code == 201 and b.login().status_code == 200
    old_token = b.token()
    # A duplicate session digest forces the real unique constraint to fail at
    # flush after old-session revocation has been staged in the same transaction.
    monkeypatch.setattr(service, 'new_token', lambda: old_token)
    failed = b.login()
    assert failed.status_code == 503 and old_token not in failed.text
    assert b.call('GET', '/api/auth/me').status_code == 200
    with Session(b.databases.application) as session:
        rows = session.scalars(select(AuthSession).where(AuthSession.user_id == b.users[0])).all()
        assert len(rows) == 1 and rows[0].revoked_at is None


@pytest.mark.parametrize('state', ['expired', 'revoked', 'disabled'])
def test_browser_invalid_database_state_clears_cookie(browser_db, state):
    b = browser_db
    assert b.signup().status_code == 201 and b.login().status_code == 200
    with b.databases.application.begin() as connection:
        if state == 'expired':
            connection.execute(update(AuthSession).where(AuthSession.user_id == b.users[0]).values(
                created_at=func.now()-text("interval '3 hours'"), expires_at=func.now()-text("interval '1 hour'")))
        elif state == 'revoked':
            connection.execute(update(AuthSession).where(AuthSession.user_id == b.users[0]).values(revoked_at=func.now()))
        else:
            connection.execute(update(User).where(User.id == b.users[0]).values(status=AccountStatus.DISABLED))
    response = b.call('GET', '/api/auth/me')
    assert response.status_code == 401 and SESSION_COOKIE not in b.clients[0].cookies
    assert any(value.startswith(SESSION_COOKIE + '=') and 'Max-Age=0' in value
               for value in response.headers.get_list('set-cookie'))


@pytest.mark.parametrize('admin', [False, True])
def test_cookie_scope_remains_personal_for_member_and_admin(browser_db, admin):
    b = browser_db
    for who in (0, 1):
        assert b.signup(who).status_code == 201 and b.login(who).status_code == 200
    if admin:
        with b.databases.application.begin() as connection:
            connection.execute(update(User).where(User.id == b.users[0]).values(role=AccountRole.ADMIN))
    own = b.call('POST', '/api/watchlist', json={'product_id': 'SIM-COMET-BEACON', 'label': 'Owner label'})
    foreign = b.call('POST', '/api/watchlist', who=1, json={'product_id': 'SIM-COMET-BEACON', 'label': 'Other label'})
    assert own.status_code == foreign.status_code == 201
    path = '/api/watchlist/' + foreign.json()['subscription_id']
    for method, payload in [('GET', {}), ('PATCH', {'json': {'label': 'Intrusion'}}), ('DELETE', {})]:
        assert b.call(method, path, **payload).status_code == 404
    assert b.call('GET', '/api/watchlist').json()['items'] == [own.json()]
    assert b.call('GET', '/api/watchlist', who=1).json()['items'] == [foreign.json()]
    foreign_session = b.call('GET', '/api/auth/sessions', who=1).json()['items'][0]['id']
    assert b.call('DELETE', '/api/auth/sessions/' + foreign_session).status_code == 404
    assert b.call('GET', '/api/auth/me', who=1).status_code == 200


def test_rejected_csrf_consumes_no_login_registration_or_reauth_attempts(browser_db):
    b = browser_db
    preauth = b.csrf()
    for path in ('register', 'login'):
        response = b.clients[0].post('/api/browser/auth/' + path,
            headers=b.headers(csrf=preauth + 'tampered'),
            json={'email': b.emails[0], 'password': PASSWORD})
        assert response.status_code == 403
    assert b.signup().status_code == 201 and b.login().status_code == 200
    with b.databases.application.connect() as connection:
        keys = [rate_key(action, scope, value) for action in ('register', 'login', 'reauth')
            for scope, value in [('account', b.emails[0]), ('peer', b.peers[0]), ('account', str(b.users[0]))]]
        before = dict(connection.execute(select(AuthRateLimit.key_digest, AuthRateLimit.attempts)
            .where(AuthRateLimit.key_digest.in_(keys))).all())
    assert sorted(before.values()) == [1, 1, 1, 1]
    for path in ('logout-all', 'change-password', 'deactivate'):
        response = b.clients[0].post('/api/auth/' + path,
            headers=b.headers(csrf='invalid'), json={'current_password': PASSWORD})
        assert response.status_code == 403
    with b.databases.application.connect() as connection:
        after = dict(connection.execute(select(AuthRateLimit.key_digest, AuthRateLimit.attempts)
            .where(AuthRateLimit.key_digest.in_(keys))).all())
    assert before == after
    assert b.call('GET', '/api/auth/me').status_code == 200


@pytest.mark.parametrize('action', ['logout-all', 'change-password', 'deactivate', 'revoke-current'])
def test_cookie_security_mutations_invalidate_durably(browser_db, action):
    b = browser_db
    assert b.signup().status_code == 201 and b.login().status_code == 200
    old_token = b.token()
    if action == 'revoke-current':
        session_id = b.call('GET', '/api/auth/sessions').json()['items'][0]['id']
        response = b.call('DELETE', '/api/auth/sessions/' + session_id)
    else:
        payload = {'current_password': PASSWORD}
        if action == 'change-password': payload['new_password'] = 'Different fictional browser password 73!'
        if action == 'deactivate': payload['confirmation'] = 'DEACTIVATE'
        response = b.call('POST', '/api/auth/' + action, json=payload)
    assert response.status_code == 204 and SESSION_COOKIE not in b.clients[0].cookies
    with TestClient(b.app, base_url=ORIGIN) as restarted:
        assert restarted.get('/api/auth/me', headers={'Cookie': SESSION_COOKIE + '=' + old_token}).status_code == 401



def test_cross_account_browser_login_rotates_previous_owner_only(browser_db):
    b = browser_db
    for who in (0, 1):
        assert b.signup(who).status_code == 201 and b.login(who).status_code == 200
    previous, independent = b.token(0), b.token(1)
    response = b.login(0, email=b.emails[1])
    assert response.status_code == 200 and response.json()['id'] == str(b.users[1])
    assert b.token(0) not in {previous, independent}
    assert b.call('GET', '/api/auth/me').json()['id'] == str(b.users[1])
    assert b.call('GET', '/api/auth/me', who=1).status_code == 200
    with Session(b.databases.application) as session:
        old = session.scalar(select(AuthSession).where(AuthSession.token_digest == token_digest(previous)))
        other = session.scalar(select(AuthSession).where(AuthSession.token_digest == token_digest(independent)))
        current = session.scalar(select(AuthSession).where(AuthSession.token_digest == token_digest(b.token())))
        assert old.revoked_at is not None and other.revoked_at is None
        assert current.user_id == b.users[1] and current.revoked_at is None
