"""Self-deactivation preserves history and fences test-only work under contention."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from datetime import UTC, datetime
import pytest
from sqlalchemy import delete, select, event
from backend.app.auth.account import AccountSecurityService
from backend.app.auth.models import AuthRateLimit
from backend.app.auth.service import rate_key
from backend.app.database.models import (User, TelegramBinding, NotificationOutbox, NotificationDeliveryAttempt,
                                         UserSubscription, StockEvent)
from backend.tests.integration.test_telegram_postgresql import telegram_graph, email_graph, observations, watch, restock, rows
from backend.tests.integration.test_account_security_postgresql import sensitive
from backend.tests.integration.test_account_security_races import block_reauthentication
from backend.tests.integration.test_notification_races import observe_competing_statement
from backend.tests.integration.test_settings_notifications import ready
from backend.tests.integration.test_settings_postgresql import scheduled
from backend.tests.integration.test_notification_delivery_postgresql import engine_service

pytestmark = pytest.mark.db_integration


@pytest.fixture
def lifecycle(telegram_graph):
    w, a, b = telegram_graph
    try: yield w, a, b
    finally:
        keys = [rate_key('reauth', 'account', str(u)) for u in w.users] + [rate_key('reauth', 'peer', 'testclient')]
        with w.databases.application.begin() as c:
            c.execute(delete(AuthRateLimit).where(AuthRateLimit.key_digest.in_(keys)))


def deactivate(w):
    return sensitive(w, 'deactivate', confirmation='DEACTIVATE')


@pytest.mark.parametrize('channel', ['EMAIL', 'TELEGRAM'])
@pytest.mark.parametrize('started', [False, True])
def test_deactivation_cancels_claims_preserves_proof_history_and_fences_late_ack(lifecycle, channel, started):
    from backend.app.notification_delivery.contracts import Outcome
    w, a, b = lifecycle; ready(w); restock(w)
    with w.databases.application.connect() as c:
        proof = c.execute(select(User.email_verified_at, User.email_consented_at, User.email_authorization_id)
                          .where(User.id == w.users[0])).one()
        binding = c.execute(select(TelegramBinding.id, TelegramBinding.consented_at, TelegramBinding.authorization_id)
                            .where(TelegramBinding.user_id == w.users[0])).one()
    saved = {r.id for r in rows(w)}
    service = engine_service(w)
    own = next(r for r in rows(w) if r.channel == channel and r.recipient_id == w.users[0])
    ticket = next(t for t in service.claim(channel, limit=20) if t.job_id == own.id)
    if started: assert service.begin(ticket) is not None
    response = deactivate(w)
    assert response.status_code == 204
    assert w.call('get', '/api/auth/me').status_code == 401
    assert w.call('get', '/api/auth/me', who=1).status_code == 200
    result = next(r for r in rows(w) if r.id == own.id)
    assert result.state == 'CANCELED' and result.claim_digest is None and result.delivered_at is None
    assert result.attempt_count == int(started)
    assert service.acknowledge(ticket, Outcome.ACCEPTED)['status'] == 'STALE'
    attempts = [r for r in rows(w, NotificationDeliveryAttempt) if r.outbox_id == own.id]
    assert len(attempts) == int(started)
    if started: assert attempts[0].outcome == 'TEST_AUTHORIZATION_REVOKED'
    assert {r.id for r in rows(w)} == saved and len(rows(w, StockEvent)) == 1
    assert all(r.state == 'PENDING' for r in rows(w) if r.channel == 'INTERNAL')
    assert all(r.state == 'PENDING' for r in rows(w) if r.recipient_id == w.users[1])
    with w.databases.application.connect() as c:
        assert c.execute(select(User.email_verified_at, User.email_consented_at, User.email_authorization_id)
                         .where(User.id == w.users[0])).one() == proof
        assert c.execute(select(TelegramBinding.id, TelegramBinding.consented_at, TelegramBinding.authorization_id)
                         .where(TelegramBinding.user_id == w.users[0])).one() == binding


@pytest.mark.parametrize('operation', ['scheduler', 'fanout', 'claim', 'telegram-revoke', 'settings'])
def test_deactivation_first_serializes_eligibility_and_owner_mutations(lifecycle, monkeypatch, operation):
    from backend.tests.integration.test_observation_postgresql import run
    w, a, b = lifecycle; ready(w)
    if operation == 'claim': restock(w)
    elif operation == 'fanout': run(w); run(w)
    reached, release = block_reauthentication(monkeypatch)
    actions = {
        'scheduler': lambda: scheduled(w, datetime(2030, 1, 1, tzinfo=UTC)),
        'fanout': lambda: run(w),
        'claim': lambda: engine_service(w).claim('EMAIL', limit=20),
        'telegram-revoke': lambda: w.call('post', '/api/telegram/link/revoke', json={}),
        'settings': lambda: w.call('patch', '/api/settings', json={'paused': True}),
    }
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(deactivate, w)
        try:
            assert reached.wait(8)
            with observe_competing_statement(w) as waiting:
                second = pool.submit(actions[operation]); waiting()
        finally: release.set()
        assert first.result(15).status_code == 204
        result = second.result(15)
    if operation in {'telegram-revoke', 'settings'}: assert result.status_code == 401
    elif operation == 'claim':
        own_ids = {r.id for r in rows(w) if r.recipient_id == w.users[0]}
        assert all(t.job_id not in own_ids for t in result)
    elif operation == 'fanout':
        assert {r.recipient_id for r in rows(w)} == {w.users[1]}
    else:
        assert result.persisted_checks == 1
        by_owner = {r.user_id: r for r in rows(w, UserSubscription)}
        assert by_owner[w.users[0]].next_check_at < by_owner[w.users[1]].next_check_at


@pytest.mark.parametrize('channel', ['EMAIL', 'TELEGRAM'])
def test_deactivation_commits_while_local_sink_is_blocked_and_ack_stays_fenced(lifecycle, monkeypatch, channel):
    from backend.app.email_delivery.transport import LocalEmailSink
    from backend.app.telegram.transport import LocalTelegramSink
    from backend.tests.integration.test_email_postgresql import process
    from backend.tests.integration.test_telegram_postgresql import tg_process
    w, a, b = lifecycle; ready(w); restock(w)
    reached, release = Event(), Event()
    sink = LocalEmailSink() if channel == 'EMAIL' else LocalTelegramSink()
    original = sink.submit
    with w.databases.application.connect() as c:
        own_email = c.scalar(select(User.email).where(User.id == w.users[0]))
    def held(message):
        if channel == 'TELEGRAM' or message.recipient == own_email:
            reached.set(); assert release.wait(15)
        return original(message)
    monkeypatch.setattr(sink, 'submit', held)
    with ThreadPoolExecutor(max_workers=2) as pool:
        work = pool.submit(process, w, sink) if channel == 'EMAIL' else pool.submit(tg_process, w, sink)
        try:
            assert reached.wait(8)
            assert pool.submit(deactivate, w).result(8).status_code == 204
        finally: release.set()
        result = work.result(15)
    assert (result.accepted if channel == 'EMAIL' else result['accepted']) == (1 if channel == 'EMAIL' else 0)
    own = next(r for r in rows(w) if r.recipient_id == w.users[0] and r.channel == channel)
    assert own.state == 'CANCELED' and own.delivered_at is None
    assert next(r for r in rows(w, NotificationDeliveryAttempt) if r.outbox_id == own.id).outcome == 'TEST_AUTHORIZATION_REVOKED'


def test_deactivation_does_not_rewrite_terminal_email_or_telegram_history(lifecycle):
    from backend.app.email_delivery.transport import LocalEmailSink
    from backend.tests.integration.test_email_postgresql import process
    from backend.tests.integration.test_telegram_postgresql import tg_process
    w, a, b = lifecycle; ready(w); restock(w)
    process(w, LocalEmailSink()); tg_process(w)
    before = {(r.id, r.state, r.attempt_count, r.terminal_reason) for r in rows(w) if r.channel != 'INTERNAL'}
    evidence = {r.id for r in rows(w, NotificationDeliveryAttempt)}
    assert deactivate(w).status_code == 204
    assert {(r.id, r.state, r.attempt_count, r.terminal_reason) for r in rows(w) if r.channel != 'INTERNAL'} == before
    assert {r.id for r in rows(w, NotificationDeliveryAttempt)} == evidence


def test_deactivation_failure_after_cancellation_ledger_flush_rolls_back_every_write(lifecycle, monkeypatch):
    from backend.app.auth import account as module
    from backend.app.auth.models import AuthSession
    from sqlalchemy.orm import Session
    w, a, b = lifecycle; ready(w); restock(w)
    own = next(r for r in rows(w) if r.channel == 'EMAIL' and r.recipient_id == w.users[0])
    service = engine_service(w)
    ticket = next(t for t in service.claim('EMAIL', limit=20) if t.job_id == own.id)
    assert service.begin(ticket) is not None
    original = module.cancel_work
    def failed(session, job, now):
        original(session, job, now)
        if job.id == own.id:
            session.flush()
            assert session.scalar(select(NotificationDeliveryAttempt.id).where(NotificationDeliveryAttempt.outbox_id == own.id)) is not None
            raise RuntimeError('FICTIONAL_PRIVATE_CANCELLATION_FAILURE')
    monkeypatch.setattr(module, 'cancel_work', failed)
    response = deactivate(w)
    assert response.status_code == 503 and 'FICTIONAL' not in response.text
    assert w.call('get', '/api/auth/me').status_code == 200
    with Session(w.databases.application) as session:
        assert session.get(User, w.users[0]).status.value == 'ACTIVE'
        assert all(r.revoked_at is None for r in session.scalars(select(AuthSession).where(AuthSession.user_id == w.users[0])))
    saved = next(r for r in rows(w) if r.id == own.id)
    assert saved.state == 'PENDING' and saved.dispatch_started_at is not None and saved.claim_digest is not None
    assert not rows(w, NotificationDeliveryAttempt)


@pytest.mark.parametrize('operation', ['begin', 'telegram-revoke', 'scheduler', 'fanout'])
def test_competing_operation_first_then_deactivation_preserves_committed_boundary(lifecycle, monkeypatch, operation):
    from backend.app.notification_delivery.service import LeaseService
    from backend.app.telegram import service as telegram_service
    from backend.app.observations.execution import MockCheckExecutor
    from backend.app.events import storage as event_storage
    from backend.tests.integration.test_observation_postgresql import run
    w, a, b = lifecycle; ready(w)
    service = engine_service(w)
    if operation == 'begin':
        restock(w)
        own = next(r for r in rows(w) if r.channel == 'EMAIL' and r.recipient_id == w.users[0])
        ticket = next(t for t in service.claim('EMAIL', limit=20) if t.job_id == own.id)
        module, name = LeaseService, 'locked_jobs'
        action = lambda: service.begin(ticket)
    elif operation == 'telegram-revoke':
        module, name = telegram_service, 'cancel_pending'
        action = lambda: w.call('post', '/api/telegram/link/revoke', json={})
    elif operation == 'scheduler':
        module, name = MockCheckExecutor, 'check_in_session'
        action = lambda: scheduled(w, datetime(2030, 1, 1, tzinfo=UTC))
    else:
        run(w); run(w)
        module, name = event_storage, 'capture_recipients'
        action = lambda: run(w)
    reached, release = Event(), Event(); original = getattr(module, name)
    def held(*args, **kwargs):
        result = original(*args, **kwargs)
        if not reached.is_set(): reached.set(); assert release.wait(15)
        return result
    monkeypatch.setattr(module, name, staticmethod(held) if module is LeaseService else held)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(action)
        try:
            assert reached.wait(8)
            with observe_competing_statement(w) as waiting:
                second = pool.submit(deactivate, w); waiting()
        finally: release.set()
        result = first.result(15)
        assert second.result(15).status_code == 204
    if operation == 'begin':
        assert result is not None
        assert next(r for r in rows(w) if r.id == own.id).state == 'CANCELED'
        assert next(r for r in rows(w, NotificationDeliveryAttempt) if r.outbox_id == own.id).outcome == 'TEST_AUTHORIZATION_REVOKED'
    elif operation == 'telegram-revoke': assert result.status_code == 200
    elif operation == 'scheduler': assert result.persisted_checks == 1
    else:
        assert result.sequence == 3 and len(rows(w, StockEvent)) == 1
        assert {r.recipient_id for r in rows(w) if r.channel == 'INTERNAL'} == set(w.users)


def test_password_change_preserves_verified_email_and_test_telegram_evidence(lifecycle):
    w, a, b = lifecycle; ready(w)
    with w.databases.application.connect() as c:
        before_user = c.execute(select(User.__table__).where(User.id == w.users[0])).mappings().one()
        before_binding = c.execute(select(TelegramBinding.__table__).where(TelegramBinding.user_id == w.users[0])).mappings().one()
    from backend.tests.integration.test_account_security_postgresql import NEW_PASSWORD
    assert sensitive(w, 'change-password', new_password=NEW_PASSWORD).status_code == 204
    with w.databases.application.connect() as c:
        assert c.execute(select(User.__table__).where(User.id == w.users[0])).mappings().one() == before_user
        assert c.execute(select(TelegramBinding.__table__).where(TelegramBinding.user_id == w.users[0])).mappings().one() == before_binding


def test_independent_guarded_workers_after_deactivation_do_not_restore_authorization(lifecycle):
    from backend.tests.integration.test_notification_delivery_processes import invoke
    w, a, b = lifecycle; ready(w); restock(w)
    assert deactivate(w).status_code == 204
    assert invoke(w, 'EMAIL')['accepted'] == 1
    assert invoke(w, 'TELEGRAM')['accepted'] == 0
    assert invoke(w, 'EMAIL')['attempted'] == 0
    assert invoke(w, 'TELEGRAM')['attempted'] == 0
    own_ids = {r.id for r in rows(w) if r.recipient_id == w.users[0]}
    assert all(r.outbox_id not in own_ids for r in rows(w, NotificationDeliveryAttempt))
    assert all(r.delivered_at is None for r in rows(w))
