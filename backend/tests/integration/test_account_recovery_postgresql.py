"""Guarded fictional email proof lifecycle. No real mailbox, provider or development user."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import json
import secrets
from types import SimpleNamespace
from threading import Event

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, event, func, select, update
from sqlalchemy.orm import Session

from backend.app.auth.config import AuthSettings
from backend.app.auth.models import AuthRateLimit, AuthSession, PasswordCredential
from backend.app.auth.recovery import RecoveryService, FictionalRecoverySink, challenge_digest
from backend.app.auth.recovery_models import AccountEmailProof, RecoveryChallenge
from backend.app.auth.security import hash_password, token_digest, verify_password
from backend.app.auth.service import AuthFailure, AuthService, login_keys, rate_key
from backend.app.browser.config import BrowserSettings
from backend.app.browser.security import SESSION_COOKIE
from backend.app.database.models import User
from backend.app.email_delivery.transport import TransportOutcome
from backend.app.main import create_app
from backend.tests.integration.test_watchlist_postgresql import watch

pytestmark = pytest.mark.db_integration
PASSWORD = 'A new fictional recovery password 89!'


@pytest.fixture
def recovery(watch):
    w = watch
    sink = FictionalRecoverySink()
    auth = AuthService(lambda: w.databases.application, lambda: AuthSettings())
    origin = 'https://localhost:5175'
    app = create_app(database_settings=w.databases.app_target.settings,
        browser_settings=BrowserSettings(origin, secrets.token_bytes(64)), recovery_transport=sink)
    emails = [f'fictional-watch-{u.hex}@example.com' for u in w.users]
    with TestClient(app, base_url=origin, client=('127.0.0.1', 50000)) as client:
        try:
            yield SimpleNamespace(w=w, auth=auth, sink=sink, service=RecoveryService(auth, sink),
                client=client, emails=emails, origin=origin)
        finally:
            with w.databases.application.begin() as c:
                c.execute(delete(RecoveryChallenge).where(RecoveryChallenge.user_id.in_(w.users)))
                c.execute(delete(AccountEmailProof).where(AccountEmailProof.user_id.in_(w.users)))
                addresses = emails + ['fictional-absent@example.com']
                keys = [rate_key(action, scope, value) for action in ['proof_request','proof_consume','login','reauth']
                    for scope, values in [('account', addresses + [str(u) for u in w.users]),
                                          ('peer', ['127.0.0.1','testclient','recovery-test'])] for value in values]
                keys += [login_keys(email, peer)[1] for email in addresses for peer in ('127.0.0.1', 'testclient', 'recovery-test')]
                c.execute(delete(AuthRateLimit).where(AuthRateLimit.key_digest.in_(keys)))


def post(r, path, data):
    proof = r.client.get('/api/browser/auth/csrf', headers={'X-StockTracker-CSRF':'bootstrap','Origin':r.origin})
    assert proof.status_code == 200
    return r.client.post('/api/browser/auth/' + path, json=data,
        headers={'Origin':r.origin, 'X-CSRF-Token':proof.json()['csrf_token']})


def issued(r, purpose='RESET_PASSWORD'):
    if purpose == 'RESET_PASSWORD': r.service.request_reset(r.emails[0], 'recovery-test')
    else: r.service.request_verification(r.w.tokens[0], 'recovery-test')
    message = [m for m in r.sink.messages if m.purpose == purpose][-1]
    return message.token


def test_verification_needs_exact_owner_token_and_never_claims_real_ownership(recovery):
    r = recovery
    r.client.cookies.set(SESSION_COOKIE, r.w.tokens[0])
    assert r.client.get('/api/browser/auth/verification').json()['email_verified'] is False
    response = post(r, 'verification/request', {})
    assert response.status_code == 202 and response.json()['delivery_enabled'] is False
    raw = r.sink.messages[-1].token
    with r.w.databases.application.connect() as c:
        before = dict(c.execute(select(User.__table__).where(User.id == r.w.users[0])).mappings().one())
        challenge = c.execute(select(RecoveryChallenge.__table__)).mappings().one()
        assert challenge['token_digest'] == challenge_digest('VERIFY_EMAIL', raw)
        assert raw not in json.dumps(dict(challenge), default=str)
    r.client.cookies.set(SESSION_COOKIE, r.w.tokens[1])
    assert post(r, 'verification/confirm', {'token':raw}).status_code == 400
    r.client.cookies.set(SESSION_COOKIE, r.w.tokens[0])
    result = post(r, 'verification/confirm', {'token':raw})
    assert result.status_code == 200
    assert result.json()['offline_verified'] is True and result.json()['email_verified'] is False
    assert result.json()['verified_at'] is not None and raw not in result.text
    assert post(r, 'verification/confirm', {'token':raw}).status_code == 400
    with r.w.databases.application.connect() as c:
        assert before == dict(c.execute(select(User.__table__).where(User.id == r.w.users[0])).mappings().one())


def test_reset_consumes_token_atomically_revokes_all_sessions_and_notifies_without_secrets(recovery):
    r = recovery; raw = issued(r)
    response = post(r, 'recovery/reset', {'email':r.emails[0], 'token':raw, 'new_password':PASSWORD})
    assert response.status_code == 204 and not response.content
    assert 'HttpOnly' in response.headers['set-cookie'] and 'Secure' in response.headers['set-cookie']
    assert r.sink.messages[-1].purpose == 'PASSWORD_CHANGED' and r.sink.messages[-1].token is None
    with r.w.databases.application.connect() as c:
        credential = c.scalar(select(PasswordCredential.password_hash).where(PasswordCredential.user_id == r.w.users[0]))
        assert verify_password(credential, PASSWORD)
        assert c.scalar(select(func.count()).select_from(AuthSession).where(AuthSession.user_id == r.w.users[0], AuthSession.revoked_at.is_(None))) == 0
        assert c.scalar(select(RecoveryChallenge.state)) == 'CONSUMED'
    assert post(r, 'recovery/reset', {'email':r.emails[0], 'token':raw, 'new_password':PASSWORD}).status_code == 400
    assert r.w.call('get', '/api/auth/me').status_code == 401


def test_enumeration_responses_and_default_delivery_disabled_are_identical(recovery):
    r = recovery
    known = post(r, 'recovery/request', {'email':r.emails[0]})
    missing = post(r, 'recovery/request', {'email':'fictional-absent@example.com'})
    assert known.status_code == missing.status_code == 202 and known.content == missing.content
    app = create_app(database_settings=r.w.databases.app_target.settings,
        browser_settings=BrowserSettings(r.origin, secrets.token_bytes(64)))
    before = len(r.sink.messages)
    with TestClient(app, base_url=r.origin, client=('127.0.0.1',50000)) as client:
        for email in [r.emails[0], 'fictional-absent@example.com']:
            proof = client.get('/api/browser/auth/csrf', headers={'X-StockTracker-CSRF':'bootstrap','Origin':r.origin}).json()['csrf_token']
            result = client.post('/api/browser/auth/recovery/request', json={'email':email},
                headers={'Origin':r.origin,'X-CSRF-Token':proof})
            assert result.status_code == 202 and result.content == known.content
        proof = client.get('/api/browser/auth/csrf', headers={'X-StockTracker-CSRF':'bootstrap','Origin':r.origin}).json()['csrf_token']
        result = client.post('/api/browser/auth/recovery/reset', json={'email':r.emails[0], 'token':secrets.token_urlsafe(32),'new_password':PASSWORD},
            headers={'Origin':r.origin,'X-CSRF-Token':proof})
        assert result.status_code == 503
    assert len(r.sink.messages) == before


@pytest.mark.parametrize('bad', ['expired','wrong-purpose','changed-password','rejected','uncertain','disabled'])
def test_invalid_or_ambiguous_evidence_cannot_reset(recovery, bad):
    r = recovery
    if bad in ['rejected','uncertain']:
        outcome = TransportOutcome.PERMANENT_FAILURE if bad == 'rejected' else TransportOutcome.AMBIGUOUS
        r.sink._outcomes.clear(); r.sink._outcomes.append(outcome)
    raw = issued(r, 'VERIFY_EMAIL' if bad == 'wrong-purpose' else 'RESET_PASSWORD')
    with r.w.databases.application.begin() as c:
        if bad == 'expired':
            c.execute(update(RecoveryChallenge).values(created_at=func.clock_timestamp()-timedelta(minutes=20), expires_at=func.clock_timestamp()-timedelta(minutes=10)))
        if bad == 'changed-password':
            c.execute(update(PasswordCredential).where(PasswordCredential.user_id == r.w.users[0]).values(password_hash=hash_password(PASSWORD)))
        if bad == 'disabled':
            c.execute(update(User).where(User.id == r.w.users[0]).values(status='DISABLED'))
    result = post(r, 'recovery/reset', {'email':r.emails[0], 'token':raw, 'new_password':PASSWORD})
    assert result.status_code == 400 and result.json()['detail'] == 'Proof is invalid, expired or no longer usable.'
    with r.w.databases.application.connect() as c:
        assert c.scalar(select(RecoveryChallenge.consumed_at)) is None


def test_resend_supersedes_only_after_fictional_acceptance(recovery):
    r = recovery; first = issued(r); second = issued(r)
    with pytest.raises(AuthFailure) as caught: r.service.reset(r.emails[0], first, PASSWORD, 'recovery-test')
    assert caught.value.status == 400
    r.sink._outcomes.clear(); r.sink._outcomes.append(TransportOutcome.AMBIGUOUS)
    third = issued(r)
    with pytest.raises(AuthFailure): r.service.reset(r.emails[0], third, PASSWORD, 'recovery-test')
    r.service.reset(r.emails[0], second, PASSWORD, 'recovery-test')


def test_duplicate_concurrent_consumers_have_one_winner(recovery):
    r = recovery; raw = issued(r)
    def run(_):
        try: r.service.reset(r.emails[0], raw, PASSWORD, 'recovery-test'); return 204
        except AuthFailure as error: return error.status
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(run, range(2))) == [204,400]
    with r.w.databases.application.connect() as c:
        assert c.scalar(select(func.count()).select_from(RecoveryChallenge).where(RecoveryChallenge.state == 'CONSUMED')) == 1


def test_rollback_cannot_leave_password_or_token_consumed(recovery):
    r = recovery; raw = issued(r)
    with r.w.databases.application.connect() as c:
        before = c.scalar(select(PasswordCredential.password_hash).where(PasswordCredential.user_id == r.w.users[0]))
    def fail(session, *_):
        if any(isinstance(row, RecoveryChallenge) and row.state == 'CONSUMED' for row in session.dirty):
            raise RuntimeError('Synthetic token rollback')
    event.listen(Session, 'before_flush', fail)
    try:
        with pytest.raises(RuntimeError, match='Synthetic token rollback'):
            r.service.reset(r.emails[0], raw, PASSWORD, 'recovery-test')
    finally: event.remove(Session, 'before_flush', fail)
    with r.w.databases.application.connect() as c:
        assert c.scalar(select(PasswordCredential.password_hash).where(PasswordCredential.user_id == r.w.users[0])) == before
        assert c.scalar(select(RecoveryChallenge.state)) == 'FICTIONAL_ACCEPTED'
        assert c.scalar(select(func.count()).select_from(AuthSession).where(AuthSession.user_id == r.w.users[0],AuthSession.revoked_at.is_(None))) == 1
    r.service.reset(r.emails[0], raw, PASSWORD, 'recovery-test')


def test_csrf_origin_auth_input_bounds_and_durable_attempt_limits(recovery):
    r = recovery; path = '/api/browser/auth/recovery/request'
    assert r.client.post(path,json={'email':r.emails[0]}).status_code == 403
    assert r.client.get('/api/browser/auth/verification').status_code == 401
    proof = r.client.get('/api/browser/auth/csrf',headers={'X-StockTracker-CSRF':'bootstrap','Origin':r.origin}).json()['csrf_token']
    assert r.client.post(path,json={'email':r.emails[0]},headers={'Origin':'https://evil.invalid','X-CSRF-Token':proof}).status_code == 403
    assert r.client.post(path,content='x'*4097,headers={'Origin':r.origin,'Content-Type':'application/json','X-CSRF-Token':proof}).status_code == 413
    assert r.client.post(path,content='{"email":"a@example.com","email":"b@example.com"}',headers={'Origin':r.origin,'Content-Type':'application/json','X-CSRF-Token':proof}).status_code == 422
    for _ in range(3): assert post(r,'recovery/request',{'email':r.emails[0]}).status_code == 202
    result = post(r,'recovery/request',{'email':r.emails[0]})
    assert result.status_code == 429 and int(result.headers['retry-after']) > 0
    raw = secrets.token_urlsafe(32)
    for _ in range(5):
        assert post(r,'recovery/reset',{'email':r.emails[0],'token':raw,'new_password':PASSWORD}).status_code == 400
    assert post(r,'recovery/reset',{'email':r.emails[0],'token':raw,'new_password':PASSWORD}).status_code == 429


def test_expiry_is_rechecked_after_waiting_for_owner_lock(recovery):
    r = recovery; raw = issued(r); waiting = Event()
    with r.w.databases.migration.connect() as lock:
        transaction = lock.begin()
        lock.execute(select(User.id).where(User.id == r.w.users[0]).with_for_update())
        def detect(conn, cursor, statement, params, context, many):
            if 'FROM stocktracker.users' in statement and 'FOR UPDATE' in statement: waiting.set()
        event.listen(r.w.databases.application, 'before_cursor_execute', detect)
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(r.service.reset, r.emails[0], raw, PASSWORD, 'recovery-test')
            try:
                assert waiting.wait(10), 'Consumer did not reach the protected owner lock'
                lock.execute(update(RecoveryChallenge).where(RecoveryChallenge.user_id == r.w.users[0]).values(
                    created_at=func.clock_timestamp()-timedelta(minutes=20), expires_at=func.clock_timestamp()-timedelta(minutes=10)))
                transaction.commit()
                with pytest.raises(AuthFailure) as caught: future.result(timeout=10)
                assert caught.value.status == 400
            finally:
                if transaction.is_active: transaction.rollback()
                event.remove(r.w.databases.application, 'before_cursor_execute', detect)


def test_existing_test_email_recipient_proof_is_not_real_ownership(recovery):
    r = recovery
    with r.w.databases.application.begin() as c:
        c.execute(update(User).where(User.id == r.w.users[0]).values(email_verified_at=func.clock_timestamp(), email_verified_digest=token_digest(r.emails[0])))
    assert r.service.status(r.w.tokens[0]).model_dump() == dict(email_verified=False,offline_only=True,delivery_enabled=False,offline_verified=False,verified_at=None)


def test_failed_issue_commit_preserves_previous_valid_proof(recovery):
    r = recovery; previous = issued(r)
    def fail(session, *_):
        if any(isinstance(row, RecoveryChallenge) and row.state == 'FICTIONAL_ACCEPTED' for row in session.dirty):
            raise RuntimeError('Synthetic issue rollback')
    event.listen(Session, 'before_flush', fail)
    try:
        with pytest.raises(RuntimeError, match='Synthetic issue rollback'): issued(r)
    finally: event.remove(Session, 'before_flush', fail)
    unusable = r.sink.messages[-1].token
    with pytest.raises(AuthFailure): r.service.reset(r.emails[0], unusable, PASSWORD, 'recovery-test')
    r.service.reset(r.emails[0], previous, PASSWORD, 'recovery-test')
