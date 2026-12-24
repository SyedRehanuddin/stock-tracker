"""Committed hash-only attempts with transport outside transactions; TEST DB only."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Event
import pytest
from sqlalchemy import select, update, func

from backend.app.auth.models import PasswordCredential
from backend.app.auth.recovery import FictionalRecoverySink
from backend.app.auth.recovery_models import RecoveryChallenge
from backend.app.auth.security import hash_password
from backend.app.auth.service import AuthFailure
from backend.app.database.models import User
from backend.app.email_delivery.transport import TransportOutcome
from backend.tests.integration.test_account_recovery_postgresql import recovery, PASSWORD
from backend.tests.integration.test_watchlist_postgresql import watch

pytestmark = pytest.mark.db_integration


def test_delivery_has_no_owner_lock_and_attempt_is_committed_before_transport(recovery, monkeypatch):
    r = recovery; observed = []; original = FictionalRecoverySink.submit
    def submit(sink, message):
        with r.w.databases.application.begin() as c:
            c.execute(select(User.id).where(User.id == r.w.users[0]).with_for_update(nowait=True))
            row = c.execute(select(RecoveryChallenge.state, RecoveryChallenge.token_digest)).one()
            observed.append(row)
        return original(sink, message)
    monkeypatch.setattr(FictionalRecoverySink, 'submit', submit)
    r.service.request_reset(r.emails[0], 'recovery-test')
    assert len(observed) == 1 and observed[0][0] == 'PENDING'
    with r.w.databases.application.connect() as c:
        assert c.scalar(select(RecoveryChallenge.state)) == 'FICTIONAL_ACCEPTED'


def test_out_of_order_acceptance_cannot_supersede_a_newer_usable_proof(recovery, monkeypatch):
    r = recovery; started = Event(); release = Event(); original = FictionalRecoverySink.submit
    first = []; count = 0
    def submit(sink, message):
        nonlocal count
        count += 1
        if count == 1:
            first.append(message.token); started.set()
            assert release.wait(10), 'Synthetic first send was not released'
        return original(sink, message)
    monkeypatch.setattr(FictionalRecoverySink, 'submit', submit)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(r.service.request_reset, r.emails[0], 'recovery-test')
        try:
            assert started.wait(10)
            r.service.request_reset(r.emails[0], 'recovery-test')
            second = r.sink.messages[-1].token
        finally: release.set()
        pending.result(timeout=10)
    with pytest.raises(AuthFailure): r.service.reset(r.emails[0], first[0], PASSWORD, 'recovery-test')
    r.service.reset(r.emails[0], second, PASSWORD, 'recovery-test')


@pytest.mark.parametrize('mutation', ['expired','credential','disabled','consumed-session'])
def test_accepted_send_cannot_authorize_stale_identity_or_expired_proof(recovery, monkeypatch, mutation):
    from backend.app.auth.models import AuthSession
    r = recovery; original = FictionalRecoverySink.submit
    def submit(sink, message):
        result = original(sink, message)
        with r.w.databases.application.begin() as c:
            if mutation == 'expired':
                c.execute(update(RecoveryChallenge).values(created_at=func.clock_timestamp()-timedelta(minutes=20),
                    expires_at=func.clock_timestamp()-timedelta(minutes=10)))
            elif mutation == 'credential':
                c.execute(update(PasswordCredential).where(PasswordCredential.user_id == r.w.users[0])
                    .values(password_hash=hash_password(PASSWORD)))
            elif mutation == 'disabled':
                c.execute(update(User).where(User.id == r.w.users[0]).values(status='DISABLED'))
            else:
                c.execute(update(AuthSession).where(AuthSession.user_id == r.w.users[0]).values(revoked_at=func.clock_timestamp()))
        return result
    monkeypatch.setattr(FictionalRecoverySink, 'submit', submit)
    r.service.request_verification(r.w.tokens[0], 'recovery-test')
    with r.w.databases.application.connect() as c:
        assert c.scalar(select(RecoveryChallenge.state)) == 'SUPERSEDED'
        assert c.scalar(select(RecoveryChallenge.consumed_at)) is None


def test_ambiguous_send_retains_committed_unusable_hash_and_never_retries(recovery, monkeypatch):
    r = recovery; calls = []
    def submit(sink, message):
        calls.append(message.token)
        raise TimeoutError('Synthetic lost acceptance')
    monkeypatch.setattr(FictionalRecoverySink, 'submit', submit)
    r.service.request_reset(r.emails[0], 'recovery-test')
    assert len(calls) == 1
    with r.w.databases.application.connect() as c:
        row = c.execute(select(RecoveryChallenge.state, RecoveryChallenge.token_digest)).one()
        assert row.state == 'UNCERTAIN' and calls[0] not in str(row)
    with pytest.raises(AuthFailure): r.service.reset(r.emails[0], calls[0], PASSWORD, 'recovery-test')


def test_crash_after_attempt_commit_never_makes_pending_proof_usable(recovery, monkeypatch):
    r = recovery
    def stop(sink, message): raise KeyboardInterrupt()
    monkeypatch.setattr(FictionalRecoverySink, 'submit', stop)
    with pytest.raises(KeyboardInterrupt): r.service.request_reset(r.emails[0], 'recovery-test')
    with r.w.databases.application.connect() as c:
        assert c.scalar(select(RecoveryChallenge.state)) == 'PENDING'
        assert c.scalar(select(RecoveryChallenge.consumed_at)) is None
