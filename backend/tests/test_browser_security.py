"""Browser transport gates, cryptographic binding and cookie contracts without DB I/O."""
from datetime import datetime, timedelta, timezone
from uuid import UUID
import pytest
from fastapi.testclient import TestClient

ORIGIN = 'https://localhost:5173'
SESSION = '__Host-stocktracker_session'
PREAUTH = '__Host-stocktracker_preauth'
TOKEN = 'A' * 43
ACCOUNT = {'id': UUID('00000000-0000-0000-0000-000000000001'),
           'email': 'fictional@example.com', 'role': 'MEMBER', 'status': 'ACTIVE',
           'created_at': datetime(2026, 1, 1, tzinfo=timezone.utc)}


def test_bootstrap_without_browser_proof_fails_closed_before_configuration():
    from backend.app.main import create_app
    with TestClient(create_app()) as client:
        response = client.get('/api/browser/auth/csrf')
        assert response.status_code == 403
        assert response.json() == {'detail': 'Browser request rejected.'}
        assert response.headers['cache-control'] == 'no-store'


@pytest.fixture
def browser():
    from backend.app.main import create_app
    from backend.app.browser.config import BrowserSettings
    from backend.app.auth.dependencies import get_runtime
    from backend.app.auth.schemas import AccountResponse
    from backend.app.auth.service import Principal, unauthorized

    class Runtime:
        def __init__(self):
            self.mutations = []
            self.valid = True

        def authenticate(self, token):
            if not self.valid or token != TOKEN:
                raise unauthorized()
            return Principal(AccountResponse(**ACCOUNT), UUID('00000000-0000-0000-0000-000000000002'))

        def register(self, data, peer, *, daily_limit):
            self.mutations.append('register')
            assert daily_limit == 20
            return AccountResponse(**ACCOUNT)

        def login_browser(self, data, peer, replace_token=None):
            self.mutations.append(('login', replace_token))
            return TOKEN, datetime.now(timezone.utc) + timedelta(seconds=120), AccountResponse(**ACCOUNT)

        def logout(self, principal):
            self.mutations.append('logout')

    runtime = Runtime()
    app = create_app(browser_settings=BrowserSettings(ORIGIN, b'K' * 32))
    app.dependency_overrides[get_runtime] = lambda: runtime
    with TestClient(app, base_url=ORIGIN) as client:
        yield client, runtime


def bootstrap(client):
    response = client.get('/api/browser/auth/csrf', headers={
        'Origin': ORIGIN, 'X-StockTracker-CSRF': 'bootstrap', 'Sec-Fetch-Site': 'same-origin'})
    assert response.status_code == 200
    return response.json()['csrf_token']


def headers(csrf):
    return {'Origin': ORIGIN, 'X-CSRF-Token': csrf, 'Content-Type': 'application/json'}


@pytest.mark.parametrize('extra', [
    {'Origin': 'https://localhost:51730'}, {'Origin': 'null'},
    {'Origin': 'https://evil.localhost:5173'}, {'Origin': 'http://localhost:5173'},
    {'Origin': ORIGIN, 'Referer': 'https://evil.invalid/path'},
    {'Origin': ORIGIN, 'Sec-Fetch-Site': 'same-site'},
    {'Origin': ORIGIN, 'Sec-Fetch-Site': 'cross-site'}, {},
])
def test_bootstrap_rejects_untrusted_source_without_cookie_or_mutation(browser, extra):
    client, runtime = browser
    response = client.get('/api/browser/auth/csrf', headers={'X-StockTracker-CSRF': 'bootstrap', **extra})
    assert response.status_code == 403
    assert 'set-cookie' not in response.headers
    assert runtime.mutations == []


def test_bootstrap_referer_fallback_and_strict_preauth_cookie(browser):
    client, _ = browser
    response = client.get('/api/browser/auth/csrf', headers={
        'Referer': ORIGIN + '/login', 'X-StockTracker-CSRF': 'bootstrap'})
    assert response.status_code == 200
    assert set(response.json()) == {'csrf_token'}
    cookie = response.headers['set-cookie']
    assert PREAUTH in cookie and 'HttpOnly' in cookie and 'Secure' in cookie
    assert 'SameSite=strict' in cookie and 'Path=/' in cookie and 'Domain=' not in cookie
    assert response.headers['cache-control'] == 'no-store'
    assert 'access-control-allow-origin' not in response.headers


@pytest.mark.parametrize('change', ['missing', 'tampered', 'form', 'foreign', 'missing-source', 'duplicate-csrf'])
def test_unsafe_browser_request_rejected_before_registration(browser, change):
    client, runtime = browser
    csrf = bootstrap(client)
    request_headers = headers(csrf)
    if change == 'missing': request_headers.pop('X-CSRF-Token')
    if change == 'tampered': request_headers['X-CSRF-Token'] = csrf[:-1] + ('A' if csrf[-1] != 'A' else 'B')
    if change == 'form': request_headers['Content-Type'] = 'application/x-www-form-urlencoded'
    if change == 'foreign': request_headers['Origin'] = 'https://foreign.invalid'
    if change == 'missing-source': request_headers.pop('Origin')
    if change == 'duplicate-csrf': request_headers = list(request_headers.items()) + [('X-CSRF-Token', csrf)]
    response = client.post('/api/browser/auth/register', headers=request_headers,
        json={'email': 'fictional@example.com', 'password': 'fictional-password'})
    assert response.status_code == 403
    assert runtime.mutations == []


def test_register_does_not_auto_login_and_login_returns_account_only(browser):
    client, runtime = browser
    csrf = bootstrap(client)
    data = {'email': 'fictional@example.com', 'password': 'fictional-password'}
    registered = client.post('/api/browser/auth/register', headers=headers(csrf), json=data)
    assert registered.status_code == 201 and SESSION not in registered.headers.get('set-cookie', '')
    response = client.post('/api/browser/auth/login', headers=headers(csrf), json=data)
    assert response.status_code == 200
    assert set(response.json()) == {'id', 'email', 'role', 'status', 'created_at'}
    assert TOKEN not in response.text
    cookies = response.headers.get_list('set-cookie')
    session = next(value for value in cookies if value.startswith(SESSION + '='))
    assert 'HttpOnly' in session and 'Secure' in session and 'SameSite=lax' in session
    assert 'Path=/' in session and 'Domain=' not in session
    import re
    assert 1 <= int(re.search(r'Max-Age=(\d+)', session).group(1)) <= 120
    assert any(value.startswith(PREAUTH + '=') and 'Max-Age=0' in value for value in cookies)
    assert runtime.mutations == ['register', ('login', None)]


def test_cookie_identity_csrf_binding_rotation_and_logout(browser):
    client, runtime = browser
    preauth_csrf = bootstrap(client)
    client.cookies.set(SESSION, TOKEN, domain='localhost.local', path='/')
    assert client.get('/api/auth/me').status_code == 200
    assert client.post('/api/browser/auth/logout', headers=headers(preauth_csrf)).status_code == 403
    csrf = bootstrap(client)
    response = client.post('/api/browser/auth/logout', headers=headers(csrf))
    assert response.status_code == 204
    assert runtime.mutations == ['logout']
    assert any(value.startswith(SESSION + '=') and 'Max-Age=0' in value
               for value in response.headers.get_list('set-cookie'))


@pytest.mark.parametrize('authorization', ['Bearer ' + TOKEN, 'Basic bad', 'malformed', ''])
def test_cookie_plus_any_authorization_is_rejected_without_fallback(browser, authorization):
    client, runtime = browser
    response = client.get('/api/auth/me', headers={'Cookie': SESSION + '=' + TOKEN,
                                                  'Authorization': authorization})
    assert response.status_code == 403
    assert runtime.mutations == []


@pytest.mark.parametrize('request_headers', [
    [('Cookie', SESSION + '=' + TOKEN + '; ' + SESSION + '=' + TOKEN)],
    [('Cookie', SESSION + '=' + TOKEN), ('Cookie', SESSION + '=' + TOKEN)],
    [('Authorization', 'Bearer ' + TOKEN), ('Authorization', 'Bearer ' + TOKEN)],
    [('Origin', ORIGIN), ('Origin', ORIGIN)],
])
def test_duplicate_credentials_or_source_headers_are_rejected(browser, request_headers):
    client, _ = browser
    response = client.get('/api/auth/me', headers=request_headers)
    assert response.status_code == 403


def test_invalid_cookie_clears_cookie_and_never_uses_bearer(browser):
    client, runtime = browser
    runtime.valid = False
    response = client.get('/api/auth/me', headers={'Cookie': SESSION + '=' + TOKEN})
    assert response.status_code == 401
    assert any(value.startswith(SESSION + '=') and 'Max-Age=0' in value
               for value in response.headers.get_list('set-cookie'))


def test_http_and_forged_forwarded_https_cannot_accept_cookie(browser):
    client, runtime = browser
    response = client.get('http://localhost:5173/api/auth/me', headers={
        'Cookie': SESSION + '=' + TOKEN, 'X-Forwarded-Proto': 'https', 'Origin': ORIGIN})
    assert response.status_code == 403
    assert runtime.mutations == []


@pytest.mark.parametrize('ambient', [{'Origin': ORIGIN}, {'Referer': ORIGIN + '/'},
                                   {'Sec-Fetch-Site': 'none'}, {'Cookie': PREAUTH + '=nonce'}])
def test_legacy_issuer_rejects_browser_ambient_requests(browser, ambient):
    client, runtime = browser
    response = client.post('/api/auth/login', headers=ambient,
        json={'email': 'fictional@example.com', 'password': 'fictional-password'})
    assert response.status_code == 403
    assert runtime.mutations == []


def test_csrf_mac_expiry_purpose_and_session_binding():
    from backend.app.browser.security import sign_csrf, valid_csrf
    key = b'K' * 32
    token = sign_csrf(key, 'preauth', 'nonce', now=1000)
    assert valid_csrf(key, token, 'preauth', 'nonce', now=1000)
    assert valid_csrf(key, token, 'preauth', 'nonce', now=1599)
    assert not valid_csrf(key, token, 'preauth', 'nonce', now=1600)
    assert not valid_csrf(key, token, 'preauth', 'nonce', now=999)
    assert not valid_csrf(key, token, 'session', 'nonce', now=1000)
    assert not valid_csrf(key, token, 'preauth', 'other', now=1000)
    assert not valid_csrf(b'L' * 32, token, 'preauth', 'nonce', now=1000)
    assert not valid_csrf(key, token + 'A', 'preauth', 'nonce', now=1000)


@pytest.mark.parametrize('origin', ['http://localhost:5173', 'https://localhost:5173/',
    'https://u:p@localhost:5173', 'https://localhost:5173/path', 'null'])
def test_browser_configuration_requires_exact_https_origin(origin):
    from backend.app.browser.config import BrowserSettings
    with pytest.raises(ValueError): BrowserSettings(origin, b'K' * 32)


def test_private_configuration_is_lazy_and_errors_are_redacted(monkeypatch):
    from backend.app.main import create_app
    monkeypatch.setenv('BROWSER_ORIGIN', 'https://localhost:5173')
    monkeypatch.setenv('BROWSER_CSRF_KEY_FILE', 'FICTIONAL-PRIVATE-KEY')
    with TestClient(create_app(), base_url=ORIGIN) as client:
        assert client.get('/health').status_code == 200
        response = client.get('/api/browser/auth/csrf', headers={
            'Origin': ORIGIN, 'X-StockTracker-CSRF': 'bootstrap'})
        assert response.status_code == 503
        assert 'FICTIONAL' not in response.text


@pytest.mark.parametrize('path', ['/api/auth/logout', '/api/auth/logout-all',
                                  '/api/auth/change-password', '/api/auth/deactivate', '/api/auth/delete-account'])
def test_successful_security_invalidation_clears_cookie(browser, monkeypatch, path):
    from backend.app.auth.account import AccountSecurityService
    client, _ = browser
    client.cookies.set(SESSION, TOKEN, domain='localhost.local', path='/')
    csrf = bootstrap(client)
    for name in ('logout_all', 'change_password', 'deactivate'):
        monkeypatch.setattr(AccountSecurityService, name, lambda *args: None)
    monkeypatch.setattr('backend.app.auth.routes.erase', lambda *args: None)
    payload = {'current_password': 'fictional-password'}
    if path.endswith('change-password'): payload['new_password'] = 'fictional-new-password'
    if path.endswith('deactivate'): payload['confirmation'] = 'DEACTIVATE'
    if path.endswith('delete-account'): payload['confirmation'] = 'DELETE'
    response = client.post(path, json=payload if not path.endswith('/logout') else None,
                           headers=headers(csrf))
    assert response.status_code == 204
    assert any(value.startswith(SESSION + '=') and 'Max-Age=0' in value
               for value in response.headers.get_list('set-cookie'))


def test_revoke_current_session_clears_cookie_but_other_session_does_not(browser, monkeypatch):
    from backend.app.auth.account import AccountSecurityService
    monkeypatch.setattr(AccountSecurityService, 'revoke', lambda *args: None)
    client, _ = browser
    client.cookies.set(SESSION, TOKEN, domain='localhost.local', path='/')
    csrf = bootstrap(client)
    other = client.delete('/api/auth/sessions/00000000-0000-0000-0000-000000000003', headers=headers(csrf))
    assert other.status_code == 204 and 'set-cookie' not in other.headers
    response = client.delete('/api/auth/sessions/00000000-0000-0000-0000-000000000002', headers=headers(csrf))
    assert response.status_code == 204
    assert any(value.startswith(SESSION + '=') and 'Max-Age=0' in value
               for value in response.headers.get_list('set-cookie'))


def test_session_replacement_passes_only_guarded_current_token(browser):
    client, runtime = browser
    client.cookies.set(SESSION, TOKEN, domain='localhost.local', path='/')
    csrf = bootstrap(client)
    response = client.post('/api/browser/auth/login', headers=headers(csrf),
        json={'email': 'fictional@example.com', 'password': 'fictional-password'})
    assert response.status_code == 200
    assert runtime.mutations == [('login', TOKEN)]


def test_streamed_body_without_json_type_is_rejected(browser):
    client, runtime = browser
    csrf = bootstrap(client)
    request_headers = headers(csrf)
    request_headers.pop('Content-Type')
    response = client.post('/api/browser/auth/register', headers=request_headers,
        content=iter([b'{"email":"fictional@example.com","password":"fictional-password"}']))
    assert response.status_code == 403
    assert runtime.mutations == []


@pytest.mark.parametrize('fail_flush', [False, True])
def test_browser_service_rotation_uses_one_transaction_and_rolls_back(monkeypatch, fail_flush):
    from contextlib import contextmanager
    from types import SimpleNamespace
    from backend.app.auth import service as module
    from backend.app.auth.config import AuthSettings
    from backend.app.auth.schemas import LoginInput
    from backend.app.auth.security import hash_password
    from backend.app.database.models import User, AccountRole, AccountStatus
    now = datetime.now(timezone.utc)
    owner = ACCOUNT['id']
    user = User(id=owner, email=ACCOUNT['email'], role=AccountRole.MEMBER,
                status=AccountStatus.ACTIVE, created_at=now)
    current = SimpleNamespace(id=UUID('00000000-0000-0000-0000-000000000002'),
        user_id=owner, created_at=now, expires_at=now+timedelta(hours=1), revoked_at=None)
    credential = SimpleNamespace(password_hash=hash_password('fictional-password'))
    events, added = [], []

    class Session:
        def scalar(self, statement):
            sql = str(statement)
            if sql.startswith('SELECT stocktracker.auth_sessions.user_id '): return owner
            if sql.startswith('SELECT stocktracker.users.id '): return owner
            if 'clock_timestamp' in sql: return now
            if 'auth_sessions' in sql: return current
            return user
        def scalars(self, statement):
            assert statement._for_update_arg is not None
            assert 'ORDER BY stocktracker.users.id' in str(statement)
            return SimpleNamespace(all=lambda: [user])
        def get(self, *args, **kwargs): return credential
        def add(self, value): added.append(value)
        def flush(self):
            if fail_flush: raise RuntimeError('fictional-insert-failure')

    session = Session()
    @contextmanager
    def scope(factory):
        events.append('begin')
        try:
            yield session
        except Exception:
            current.revoked_at = None
            added.clear()
            events.append('rollback')
            raise
        else: events.append('commit')
    monkeypatch.setattr(module, 'session_scope', scope)
    monkeypatch.setattr(module, 'build_session_factory', lambda engine: None)
    auth = module.AuthService(lambda: object(), lambda: AuthSettings())
    monkeypatch.setattr(auth, 'reserve', lambda *args: None)
    data = LoginInput(email=ACCOUNT['email'], password='fictional-password')
    if fail_flush:
        with pytest.raises(RuntimeError): auth.login_browser(data, 'fictional-peer', replace_token=TOKEN)
        assert events == ['begin', 'rollback'] and current.revoked_at is None and added == []
    else:
        token, expires, account = auth.login_browser(data, 'fictional-peer', replace_token=TOKEN)
        assert events == ['begin', 'commit'] and current.revoked_at == now
        assert len(added) == 1 and added[0].user_id == owner
        assert token != TOKEN and len(token) == 43 and account.id == owner
        assert added[0].expires_at == expires and expires == now+timedelta(hours=1)


@pytest.mark.parametrize('metadata', [{'Sec-Fetch-Mode': 'navigate'}, {'Sec-Fetch-Dest': 'image'}])
def test_bootstrap_rejects_navigation_or_image_fetches(browser, metadata):
    client, _ = browser
    response = client.get('/api/browser/auth/csrf', headers={
        'Origin': ORIGIN, 'X-StockTracker-CSRF': 'bootstrap', **metadata})
    assert response.status_code == 403 and 'set-cookie' not in response.headers


def test_foreign_host_cannot_be_authorized_by_origin_or_forwarded_host(browser):
    client, _ = browser
    response = client.get('/api/browser/auth/csrf', headers={
        'Host': 'foreign.invalid', 'X-Forwarded-Host': 'localhost:5173',
        'Origin': ORIGIN, 'X-StockTracker-CSRF': 'bootstrap'})
    assert response.status_code == 403


def test_expired_csrf_and_replaced_preauth_nonce_cannot_register(browser, monkeypatch):
    from backend.app.browser import security
    client, runtime = browser
    monkeypatch.setattr(security.time, 'time', lambda: 1000)
    csrf = bootstrap(client)
    monkeypatch.setattr(security.time, 'time', lambda: 1600)
    expired = client.post('/api/browser/auth/register', headers=headers(csrf),
        json={'email': 'fictional@example.com', 'password': 'fictional-password'})
    assert expired.status_code == 403 and runtime.mutations == []
    monkeypatch.setattr(security.time, 'time', lambda: 1000)
    bootstrap(client)
    replaced = client.post('/api/browser/auth/register', headers=headers(csrf),
        json={'email': 'fictional@example.com', 'password': 'fictional-password'})
    assert replaced.status_code == 403 and runtime.mutations == []


def test_invalid_session_bootstrap_fails_and_clears_matching_cookies(browser):
    client, runtime = browser
    runtime.valid = False
    response = client.get('/api/browser/auth/csrf', headers={
        'Cookie': SESSION + '=' + TOKEN, 'Origin': ORIGIN, 'X-StockTracker-CSRF': 'bootstrap'})
    assert response.status_code == 401
    assert 'csrf_token' not in response.text
    cookies = response.headers.get_list('set-cookie')
    assert len(cookies) == 2
    assert all('Max-Age=0' in value and 'HttpOnly' in value and 'Secure' in value
               and 'Path=/' in value and 'Domain=' not in value for value in cookies)


def test_environment_overrides_ignored_browser_configuration_and_key_is_not_repr(tmp_path):
    from backend.app.browser.config import BrowserSettings
    key_file = tmp_path / 'csrf.key'
    key_file.write_bytes(b'FICTIONAL-SECRET-KEY-MATERIAL-ONLY' * 2)
    environment_file = tmp_path / 'browser.env'
    environment_file.write_text('BROWSER_ORIGIN=https://wrong.invalid\nBROWSER_CSRF_KEY_FILE=wrong\n', encoding='utf-8')
    settings = BrowserSettings.from_environment({'BROWSER_ORIGIN': ORIGIN,
        'BROWSER_CSRF_KEY_FILE': str(key_file)}, env_file=environment_file)
    assert settings.origin == ORIGIN and settings.csrf_key == key_file.read_bytes()
    assert 'FICTIONAL' not in repr(settings)
