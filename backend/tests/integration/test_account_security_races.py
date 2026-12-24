"""Security linearization observed using PostgreSQL locks, not timing guesses."""
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
from threading import Event
import pytest
from sqlalchemy import event, select, update
from sqlalchemy.engine import Engine
from backend.app.auth.account import AccountSecurityService
from backend.app.auth.models import AuthSession
from backend.app.database.models import User
from backend.tests.integration.test_account_security_postgresql import account, watch, sensitive, PASSWORD, NEW_PASSWORD
from backend.tests.integration.test_notification_races import wait_for_lock, observe_competing_statement

pytestmark = pytest.mark.db_integration


@contextmanager
def user_wait(w):
    started = Event(); pids = []
    def capture(c, cursor, sql, params, context, many):
        if 'FROM stocktracker.users' in sql and 'FOR UPDATE' in sql:
            pids.append(c.connection.driver_connection.info.backend_pid); started.set()
    event.listen(Engine, 'before_cursor_execute', capture)
    def waiting():
        assert started.wait(8)
        wait_for_lock(w, pids[0])
    try: yield waiting
    finally: event.remove(Engine, 'before_cursor_execute', capture)


def block_reauthentication(monkeypatch):
    reached, release = Event(), Event()
    original = AccountSecurityService._verify
    def held(*args):
        result = original(*args)
        reached.set(); assert release.wait(15)
        return result
    monkeypatch.setattr(AccountSecurityService, '_verify', staticmethod(held))
    return reached, release


def login(w, password=PASSWORD):
    return w.clients[0].post('/api/auth/login', json={
        'email': f'fictional-watch-{w.users[0].hex}@example.com', 'password': password})


@pytest.mark.parametrize('action', ['change-password', 'logout-all'])
@pytest.mark.parametrize('login_first', [False, True])
def test_login_and_bulk_invalidation_have_real_transaction_order(account, monkeypatch, action, login_first):
    w = account
    if login_first:
        from backend.app.auth import service
        reached, release = Event(), Event(); original = service.verify_password
        def held(*args):
            result = original(*args)
            if not reached.is_set():
                reached.set(); assert release.wait(15)
            return result
        monkeypatch.setattr(service, 'verify_password', held)
    else:
        reached, release = block_reauthentication(monkeypatch)
    change = lambda: sensitive(w, action, **({'new_password': NEW_PASSWORD} if action == 'change-password' else {}))
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(login if login_first else change, w) if login_first else pool.submit(change)
        try:
            assert reached.wait(8)
            with user_wait(w) as waiting:
                second = pool.submit(change) if login_first else pool.submit(login, w)
                waiting()
        finally: release.set()
        a, b = first.result(15), second.result(15)
    login_result, changed = (a, b) if login_first else (b, a)
    assert changed.status_code == 204
    if action == 'change-password' and not login_first:
        assert login_result.status_code == 401
    else:
        assert login_result.status_code == 200
        response = w.clients[0].get('/api/auth/me', headers={'Authorization': 'Bearer ' + login_result.json()['access_token']})
        assert response.status_code == (401 if login_first else 200)


def test_two_concurrent_password_changes_cannot_keep_old_authorization(account, monkeypatch):
    w = account; reached, release = block_reauthentication(monkeypatch)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(sensitive, w, 'change-password', new_password=NEW_PASSWORD)
        try:
            assert reached.wait(8)
            with user_wait(w) as waiting:
                second = pool.submit(sensitive, w, 'change-password', new_password='Another fictional password 55!')
                waiting()
        finally: release.set()
        assert first.result(15).status_code == 204
        assert second.result(15).status_code == 401
    assert login(w, NEW_PASSWORD).status_code == 200
    assert login(w, PASSWORD).status_code == 401


@pytest.mark.parametrize('operation', ['settings', 'tracking', 'telegram', 'revoke', 'logout'])
def test_revocation_is_rechecked_after_user_lock_wait(account, operation):
    w = account
    sid = w.add().json()['subscription_id']
    own = w.call('get', '/api/auth/sessions').json()['items'][0]['id']
    calls = {
        'settings': lambda: w.call('patch', '/api/settings', json={'paused': True}),
        'tracking': lambda: w.call('patch', '/api/watchlist/'+sid+'/tracking', json={'paused': True}),
        'telegram': lambda: w.call('post', '/api/telegram/link/start', json={}),
        'revoke': lambda: w.call('delete', '/api/auth/sessions/'+own),
        'logout': lambda: w.call('post', '/api/auth/logout'),
    }
    with ThreadPoolExecutor(max_workers=1) as pool:
        with w.databases.application.begin() as c:
            c.execute(select(User.id).where(User.id == w.users[0]).with_for_update())
            with user_wait(w) as waiting:
                pending = pool.submit(calls[operation]); waiting()
            c.execute(update(AuthSession).where(AuthSession.user_id == w.users[0]).values(revoked_at=AuthSession.created_at))
        assert pending.result(15).status_code == 401


@pytest.mark.parametrize('operation', ['settings', 'tracking', 'telegram'])
def test_account_disable_blocks_waiting_personal_mutations(account, operation):
    w = account; sid = w.add().json()['subscription_id']
    method, path, body = ('patch', '/api/settings', {'paused': True}) if operation == 'settings' else (
        ('patch', '/api/watchlist/'+sid+'/tracking', {'paused': True}) if operation == 'tracking' else
        ('post', '/api/telegram/link/start', {}))
    with ThreadPoolExecutor(max_workers=1) as pool:
        with w.databases.application.begin() as c:
            c.execute(select(User.id).where(User.id == w.users[0]).with_for_update())
            with user_wait(w) as waiting:
                pending = pool.submit(w.call, method, path, json=body); waiting()
            c.execute(update(User).where(User.id == w.users[0]).values(status='DISABLED'))
        assert pending.result(15).status_code == 401


def test_concurrent_requests_with_one_bearer_are_owner_bound(account):
    w = account
    with ThreadPoolExecutor(max_workers=6) as pool:
        responses = list(pool.map(lambda _: w.call('get', '/api/auth/sessions'), range(12)))
    assert all(r.status_code == 200 and len(r.json()['items']) == 1 for r in responses)
    assert len({r.json()['items'][0]['id'] for r in responses}) == 1
