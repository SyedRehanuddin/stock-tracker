"""Fictional owner security operations against the guarded PostgreSQL test DB."""
from uuid import UUID, uuid4
from datetime import timedelta
from concurrent.futures import ThreadPoolExecutor
from threading import Event
import pytest
from sqlalchemy import delete, select, func, update, text, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session
from backend.tests.integration.test_watchlist_postgresql import watch
from backend.app.auth.models import AuthSession, AuthRateLimit, PasswordCredential
from backend.app.auth.service import login_keys, rate_key
from backend.app.auth.service import AuthService, AuthFailure
from backend.app.auth.config import AuthSettings
from backend.app.database.session import session_scope, build_session_factory
from backend.tests.integration.test_notification_races import wait_for_lock
from backend.app.auth.security import verify_password
from backend.app.database.models import User

pytestmark = pytest.mark.db_integration
PASSWORD = 'Fictional watchlist password 42!'
NEW_PASSWORD = 'A different fictional password 73!'


@pytest.fixture
def account(watch):
    try:
        yield watch
    finally:
        from backend.app.database.models import TelegramLinkChallenge
        keys = [rate_key('reauth', 'account', str(u)) for u in watch.users]
        keys += [rate_key('reauth', 'peer', peer) for peer in ('testclient', '127.0.0.1')]
        keys += [rate_key('login', 'account', f'fictional-watch-{u.hex}@example.com') for u in watch.users]
        keys += [login_keys(f'fictional-watch-{u.hex}@example.com', peer)[1] for u in watch.users for peer in ('testclient', '127.0.0.1')]
        keys += [rate_key('login', 'peer', peer) for peer in ('testclient', '127.0.0.1')]
        with watch.databases.application.begin() as c:
            c.execute(delete(TelegramLinkChallenge).where(TelegramLinkChallenge.user_id.in_(watch.users)))
            c.execute(delete(AuthRateLimit).where(AuthRateLimit.key_digest.in_(keys)))


def sensitive(w, action, **body):
    return w.call('post', '/api/auth/' + action, json={'current_password': PASSWORD} | body)


def test_session_list_safe_owner_and_current_revoke(account):
    w = account
    response = w.call('get', '/api/auth/sessions')
    assert response.status_code == 200
    assert response.headers['cache-control'] == 'no-store'
    own = response.json()['items']
    assert len(own) == 1 and own[0]['current'] is True and own[0]['status'] == 'ACTIVE'
    assert set(own[0]) == {'id', 'created_at', 'expires_at', 'revoked_at', 'current', 'status'}
    foreign = w.call('get', '/api/auth/sessions', who=1).json()['items'][0]['id']
    for target in (foreign, str(uuid4())):
        assert w.call('delete', '/api/auth/sessions/' + target).status_code == 404
    assert w.call('delete', '/api/auth/sessions/' + own[0]['id']).status_code == 204
    assert w.call('get', '/api/auth/me').status_code == 401
    assert w.call('get', '/api/auth/me', who=1).status_code == 200


@pytest.mark.parametrize('action', ['logout-all', 'change-password', 'deactivate'])
def test_sensitive_operations_reauthenticate_and_revoke_every_session(account, action):
    w = account
    for _ in range(2):
        assert w.clients[0].post('/api/auth/login', json={
            'email': f'fictional-watch-{w.users[0].hex}@example.com', 'password': PASSWORD}).status_code == 200
    extra = {'new_password': NEW_PASSWORD} if action == 'change-password' else {}
    if action == 'deactivate': extra['confirmation'] = 'DEACTIVATE'
    wrong = sensitive(w, action, **(extra | {'current_password': 'Wrong fictional password'}))
    assert wrong.status_code == 403
    assert w.call('get', '/api/auth/me').status_code == 200
    result = sensitive(w, action, **extra)
    assert result.status_code == 204
    assert w.call('get', '/api/auth/me').status_code == 401
    assert w.call('get', '/api/auth/me', who=1).status_code == 200
    with Session(w.databases.application) as s:
        sessions = s.scalars(select(AuthSession).where(AuthSession.user_id == w.users[0])).all()
        assert len(sessions) == 3 and all(r.revoked_at is not None for r in sessions)
        user = s.get(User, w.users[0])
        assert user.role.value == 'MEMBER'
        assert user.status.value == ('DISABLED' if action == 'deactivate' else 'ACTIVE')
        credential = s.get(PasswordCredential, w.users[0])
        assert verify_password(credential.password_hash, NEW_PASSWORD if action == 'change-password' else PASSWORD)


def test_same_password_is_deliberately_rejected(account):
    response = sensitive(account, 'change-password', new_password=PASSWORD)
    assert response.status_code == 409
    assert account.call('get', '/api/auth/me').status_code == 200


def test_expiry_after_session_row_lock_wait_is_rejected(account):
    w = account
    with w.databases.application.begin() as c:
        c.execute(update(AuthSession).where(AuthSession.user_id == w.users[0])
                  .values(expires_at=func.clock_timestamp() + timedelta(seconds=2)))
    auth = AuthService(lambda: w.databases.application, lambda: AuthSettings())
    started = Event(); pids = []
    def capture(c, cursor, statement, parameters, context, many):
        if 'FOR UPDATE' in statement and 'FROM stocktracker.auth_sessions' in statement:
            pids.append(c.connection.driver_connection.info.backend_pid); started.set()
    def attempt():
        try:
            with session_scope(build_session_factory(w.databases.application)) as s:
                auth.authenticate_in_session(s, w.tokens[0], lock=True)
            return 'AUTHORIZED'
        except AuthFailure as error:
            return error.status
    event.listen(Engine, 'before_cursor_execute', capture)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            with w.databases.application.begin() as c:
                c.execute(select(AuthSession.id).where(AuthSession.user_id == w.users[0]).with_for_update())
                # Clear capture of this thread's lock; observe the competing backend.
                pids.clear(); started.clear()
                pending = pool.submit(attempt)
                assert started.wait(5)
                wait_for_lock(w, pids[0])
                # Actual DB clock expiry while the competing backend is observed blocked.
                c.execute(text('SELECT pg_sleep(2.1)'))
            assert pending.result(10) == 401
    finally:
        event.remove(Engine, 'before_cursor_execute', capture)


def test_login_rereads_credential_after_user_lock_wait(account):
    from backend.app.auth.security import hash_password
    w = account
    started = Event(); pids = []
    def capture(c, cursor, statement, parameters, context, many):
        if 'FOR UPDATE' in statement and 'FROM stocktracker.users' in statement:
            pids.append(c.connection.driver_connection.info.backend_pid); started.set()
    event.listen(Engine, 'before_cursor_execute', capture)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            with w.databases.application.begin() as c:
                c.execute(select(User.id).where(User.id == w.users[0]).with_for_update())
                pids.clear(); started.clear()
                pending = pool.submit(w.clients[0].post, '/api/auth/login', json={
                    'email': f'fictional-watch-{w.users[0].hex}@example.com', 'password': PASSWORD})
                assert started.wait(5)
                wait_for_lock(w, pids[0])
                c.execute(update(PasswordCredential).where(PasswordCredential.user_id == w.users[0])
                          .values(password_hash=hash_password(NEW_PASSWORD)))
            assert pending.result(10).status_code == 401
    finally:
        event.remove(Engine, 'before_cursor_execute', capture)


def test_owned_expired_revoked_sessions_pagination_and_ids_are_not_credentials(account):
    import secrets
    from backend.app.auth.security import token_digest
    w = account
    now = None
    with w.databases.application.begin() as c:
        now = c.scalar(select(func.clock_timestamp()))
        for expired in (False, True):
            c.execute(AuthSession.__table__.insert().values(id=uuid4(), user_id=w.users[0],
                token_digest=token_digest(secrets.token_urlsafe(32)), created_at=now-timedelta(days=2),
                expires_at=now + (timedelta(days=-1) if expired else timedelta(hours=1))))
    first = w.call('get', '/api/auth/sessions?limit=1').json()
    assert first['next_cursor'] == first['items'][0]['id']
    second = w.call('get', '/api/auth/sessions?limit=1&cursor=' + first['next_cursor']).json()
    third = w.call('get', '/api/auth/sessions?limit=1&cursor=' + second['next_cursor']).json()
    all_items = first['items'] + second['items'] + third['items']
    assert len({item['id'] for item in all_items}) == 3 and third['next_cursor'] is None
    expired = next(item for item in all_items if item['status'] == 'EXPIRED')
    path = '/api/auth/sessions/' + expired['id']
    assert w.call('delete', path).status_code == 204
    assert w.call('delete', path).status_code == 204
    assert w.call('get', '/api/auth/sessions').json()['items'][-1]['status'] in {'REVOKED', 'ACTIVE'}
    assert w.clients[0].get('/api/auth/me', headers={'Authorization': 'Bearer ' + expired['id']}).status_code == 401
    foreign = w.call('get', '/api/auth/sessions', who=1).json()['items'][0]['id']
    for cursor in (foreign, str(uuid4())):
        result = w.call('get', '/api/auth/sessions?cursor=' + cursor)
        assert result.status_code == 404 and result.json() == {'detail': 'Session not found.'}


def test_reauthentication_limits_share_owner_bucket_and_survive_failures(account):
    w = account
    actions = [('logout-all', {}), ('change-password', {'new_password': NEW_PASSWORD}),
               ('deactivate', {'confirmation': 'DEACTIVATE'})]
    for i in range(5):
        action, extra = actions[i % 3]
        assert sensitive(w, action, **(extra | {'current_password': 'Wrong fictional password'})).status_code == 403
    response = sensitive(w, 'logout-all')
    assert response.status_code == 429 and int(response.headers['retry-after']) > 0
    assert response.headers['cache-control'] == 'no-store'
    with w.databases.application.connect() as c:
        assert c.scalar(select(AuthRateLimit.attempts).where(
            AuthRateLimit.key_digest == rate_key('reauth', 'account', str(w.users[0])))) == 6
    # An independent owner behind the same peer retains its own budget.
    assert w.call('post', '/api/auth/logout-all', who=1, json={'current_password': PASSWORD}).status_code == 204


@pytest.mark.parametrize('action', ['logout-all', 'change-password', 'deactivate'])
def test_account_mutation_database_failure_rolls_back_atomically_and_redacts(account, action):
    w = account
    def fail(c, cursor, statement, parameters, context, many):
        table = {'logout-all': 'auth_sessions', 'change-password': 'password_credentials', 'deactivate': 'users'}[action]
        if statement.startswith('UPDATE stocktracker.' + table):
            raise RuntimeError('FICTIONAL_PRIVATE_PASSWORD_TOKEN_DATABASE_URL')
    event.listen(w.databases.application, 'after_cursor_execute', fail)
    # HTTP request engines are distinct, so observe the Engine class boundary.
    event.listen(Engine, 'after_cursor_execute', fail)
    try:
        extra = {'new_password': NEW_PASSWORD} if action == 'change-password' else {}
        if action == 'deactivate': extra['confirmation'] = 'DEACTIVATE'
        response = sensitive(w, action, **extra)
        assert response.status_code == 503
        assert response.json() == {'detail': 'Authentication service unavailable.'}
        assert 'FICTIONAL' not in response.text
    finally:
        event.remove(w.databases.application, 'after_cursor_execute', fail)
        event.remove(Engine, 'after_cursor_execute', fail)
    assert w.call('get', '/api/auth/me').status_code == 200
    with Session(w.databases.application) as s:
        assert s.get(User, w.users[0]).status.value == 'ACTIVE'
        assert verify_password(s.get(PasswordCredential, w.users[0]).password_hash, PASSWORD)
        assert all(r.revoked_at is None for r in s.scalars(select(AuthSession).where(AuthSession.user_id == w.users[0])))
        assert s.scalar(select(AuthRateLimit.attempts).where(
            AuthRateLimit.key_digest == rate_key('reauth', 'account', str(w.users[0])))) == 1


@pytest.fixture
def actors(account):
    from fastapi.testclient import TestClient
    from backend.app.auth.security import hash_password, token_digest, new_token
    w = account
    user, token = uuid4(), new_token()
    with w.databases.application.begin() as c:
        now = c.scalar(select(func.clock_timestamp()))
        c.execute(User.__table__.insert().values(id=user, email=f'fictional-watch-{user.hex}@example.com', role='ADMIN'))
        c.execute(PasswordCredential.__table__.insert().values(user_id=user, password_hash=hash_password(PASSWORD)))
        c.execute(AuthSession.__table__.insert().values(id=uuid4(), user_id=user, token_digest=token_digest(token),
                                                     created_at=now, expires_at=now+timedelta(hours=1)))
    w.users.append(user); w.tokens.append(token)
    with TestClient(w.app) as client:
        w.clients.append(client)
        yield w


@pytest.mark.parametrize('who', [1, 2])
def test_member_and_admin_cannot_access_any_foreign_subscription_or_session(actors, who):
    w = actors
    sid = w.add().json()['subscription_id']
    root = '/api/watchlist/' + sid
    requests = [('get', root, None), ('patch', root, {'label': 'Intruder'}), ('delete', root, None),
                ('get', root+'/tracking', None), ('patch', root+'/tracking', {'paused': True}),
                ('get', root+'/latest-check', None), ('get', root+'/history', None), ('get', root+'/events', None)]
    for method, path, body in requests:
        response = w.call(method, path, who=who, **({} if body is None else {'json': body}))
        unknown = w.call(method, path.replace(sid, str(uuid4())), who=who, **({} if body is None else {'json': body}))
        assert response.status_code == unknown.status_code == 404
        assert response.json() == unknown.json()
        assert response.headers['cache-control'] == 'no-store'
    own = w.call('get', '/api/auth/sessions').json()['items'][0]['id']
    assert own not in w.call('get', '/api/auth/sessions', who=who).text
    assert w.call('delete', '/api/auth/sessions/'+own, who=who).status_code == 404
    assert w.call('get', '/api/watchlist', who=who).json()['items'] == []
    assert w.call('get', '/api/notifications', who=who).json()['items'] == []
    assert w.call('get', '/api/auth/me', who=who).json()['role'] == ('MEMBER' if who == 1 else 'ADMIN')


@pytest.mark.parametrize('path,method,body', [
    ('/api/settings', 'patch', {'paused': True}), ('/api/telegram/link/start', 'post', {}),
    ('/api/telegram/link/revoke', 'post', {}), ('/api/telegram/consent', 'post', {'enabled': False}),
    ('/api/auth/logout-all', 'post', {'current_password': PASSWORD}),
    ('/api/auth/change-password', 'post', {'current_password': PASSWORD, 'new_password': NEW_PASSWORD}),
    ('/api/auth/deactivate', 'post', {'current_password': PASSWORD, 'confirmation': 'DEACTIVATE'}),
])
def test_implicit_owner_routes_reject_targeting_or_privilege_assignment(actors, path, method, body):
    w = actors
    for who in (1, 2):
        result = w.call(method, path, who=who, json=body | {'user_id': str(w.users[0]), 'role': 'ADMIN', 'status': 'ACTIVE'})
        assert result.status_code == 422 and result.json() == {'detail': 'Invalid request.'}
    assert w.call('get', '/api/auth/me').status_code == 200


def test_settings_and_telegram_are_implicit_owner_only_and_email_stays_unverified(actors):
    w = actors
    assert w.call('patch', '/api/settings', json={'paused': True}).status_code == 200
    assert w.call('post', '/api/telegram/link/start', json={}).status_code == 200
    for who in (1, 2):
        assert w.call('get', '/api/settings', who=who).json()['paused'] is False
        assert w.call('get', '/api/telegram/link/status', who=who).json()['challenge_state'] == 'NONE'
        assert w.call('post', '/api/telegram/link/revoke', who=who, json={}).status_code == 200
    assert w.call('get', '/api/telegram/link/status').json()['challenge_state'] == 'PENDING'
    # Remove fixture-owned challenge before the shared watch fixture deletes users.
    from backend.app.database.models import TelegramLinkChallenge
    with w.databases.application.begin() as c:
        c.execute(delete(TelegramLinkChallenge).where(TelegramLinkChallenge.user_id.in_(w.users)))
    assert sensitive(w, 'change-password', new_password=NEW_PASSWORD).status_code == 204
    with Session(w.databases.application) as s:
        for user in w.users:
            row = s.get(User, user)
            assert row.email_verified_at is None and row.email_verified_digest is None
            assert row.email_consented_at is None and row.email_authorization_id is None


@pytest.mark.parametrize('condition', ['expired', 'revoked', 'disabled'])
def test_every_registered_personal_operation_rejects_invalidated_accounts(account, condition):
    w = account
    sid = w.add().json()['subscription_id']
    with w.databases.application.begin() as c:
        if condition == 'disabled': c.execute(update(User).where(User.id == w.users[0]).values(status='DISABLED'))
        elif condition == 'expired':
            created = c.scalar(select(AuthSession.created_at).where(AuthSession.user_id == w.users[0]))
            c.execute(update(AuthSession).where(AuthSession.user_id == w.users[0])
                      .values(expires_at=created + timedelta(microseconds=1)))
        else: c.execute(update(AuthSession).where(AuthSession.user_id == w.users[0]).values(revoked_at=AuthSession.created_at))
    public = {'/health', '/api/mock-catalog', '/api/auth/register', '/api/auth/login',
              '/api/tracker/telegram/webhook',  # Telegram's own secret guards it, not a sign-in; see test_telegram_bot_postgresql.py.
              '/api/tracker/demo',  # The same for everyone; see test_tracker_postgresql.py.
              '/api/tracker/shared/{code}'}  # Anyone with the link may read it; see test_public_pages_postgresql.py.
    paths = w.app.openapi()['paths']
    checked = set()
    for path, operations in paths.items():
        if path in public: continue
        target = path.replace('{subscription_id}', sid).replace('{session_id}', str(uuid4())).replace('{watch_id}', str(uuid4())).replace('{purchase_id}', str(uuid4())).replace('{asin}', 'B0GQTSHLLR')
        for method in operations:
            body = {}
            if method == 'patch': body = {'paused': True} if path.endswith('/tracking') or path == '/api/settings' else {'label': 'Fictional label'}
            if path.endswith('/consent'): body = {'enabled': False}
            if path.endswith('/logout-all'): body = {'current_password': PASSWORD}
            if path.endswith('/change-password'): body = {'current_password': PASSWORD, 'new_password': NEW_PASSWORD}
            if path.endswith('/deactivate'): body = {'current_password': PASSWORD, 'confirmation': 'DEACTIVATE'}
            if path.endswith('/delete-account'): body = {'current_password': PASSWORD, 'confirmation': 'DELETE'}
            if method == 'post' and path == '/api/watchlist': body = {'product_id': 'SIM-ORBIT-MOUSE'}
            if method == 'post' and path == '/api/watchlist/amazon':
                body = {'input': 'B0GQTSHLLR', 'country': 'in', 'pin': '700001'}
            if path.startswith('/api/tracker/'): body = {'product': 'B0GQTSHLLR'} if path.endswith(('/products', '/find')) else {'asin': 'B0GQTSHLLR'} if path.endswith('/shops') else {'paid': '100'} if '/bought' in path else {}
            result = w.call(method, target, **({'json': body} if method in {'post', 'patch'} else {}))
            # Browser-only endpoints reject bearer transport before touching
            # session state; all original personal bearer operations stay 401.
            expected = 403 if path.startswith('/api/browser/') else 401
            assert result.status_code == expected, (method, path, condition)
            assert result.headers['cache-control'] == 'no-store'
            checked.add((method, path))
    assert ('post', '/api/watchlist/amazon') in checked
    assert len({item for item in checked if not item[1].startswith('/api/browser/')}) == 51
    assert {item for item in checked if item[1].startswith('/api/browser/')} == {
        ('get', '/api/browser/auth/csrf'), ('post', '/api/browser/auth/register'),
        ('post', '/api/browser/auth/login'), ('post', '/api/browser/auth/logout'),
        ('get', '/api/browser/auth/verification'), ('post', '/api/browser/auth/verification/request'),
        ('post', '/api/browser/auth/verification/confirm'), ('post', '/api/browser/auth/recovery/request'),
        ('post', '/api/browser/auth/recovery/reset'),
        ('post', '/api/browser/auth/password/forgot'), ('post', '/api/browser/auth/password/reset'),
        ('post', '/api/browser/auth/email/confirm'), ('post', '/api/browser/auth/email/stop')}


def test_reauthentication_peer_limit_serializes_independent_owners_and_new_instances(databases):
    subjects = [str(uuid4()) for _ in range(41)]
    peer = 'fictional-reauth-peer-' + uuid4().hex
    keys = [rate_key('reauth', 'account', subject) for subject in subjects] + [rate_key('reauth', 'peer', peer)]
    def reserve(subject):
        service = AuthService(lambda: databases.application, lambda: AuthSettings())
        try:
            service.reserve(subject, peer, 'reauth')
            return 204
        except AuthFailure as error: return error.status
    try:
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(reserve, subjects[:40]))
        assert results.count(204) == 30 and results.count(429) == 10
        assert reserve(subjects[-1]) == 429
        with databases.application.connect() as c:
            assert c.scalar(select(AuthRateLimit.attempts).where(
                AuthRateLimit.key_digest == rate_key('reauth', 'peer', peer))) == 31
            assert c.scalar(select(AuthRateLimit.attempts).where(
                AuthRateLimit.key_digest == rate_key('reauth', 'account', subjects[-1]))) == 1
    finally:
        with databases.application.begin() as c:
            c.execute(delete(AuthRateLimit).where(AuthRateLimit.key_digest.in_(keys)))


def test_login_rehashes_older_argon2_profile_without_weakening_current_policy(account):
    from argon2 import PasswordHasher
    from backend.app.auth.security import HASHER
    w = account
    old_hash = PasswordHasher(time_cost=2, memory_cost=32768, parallelism=2).hash(PASSWORD)
    with w.databases.application.begin() as c:
        c.execute(update(PasswordCredential).where(PasswordCredential.user_id == w.users[0]).values(password_hash=old_hash))
    assert w.clients[0].post('/api/auth/login', json={
        'email': f'fictional-watch-{w.users[0].hex}@example.com', 'password': PASSWORD}).status_code == 200
    with Session(w.databases.application) as session:
        updated = session.get(PasswordCredential, w.users[0]).password_hash
        assert updated != old_hash and not HASHER.check_needs_rehash(updated)
        assert verify_password(updated, PASSWORD)
