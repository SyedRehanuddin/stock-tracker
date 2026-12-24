"""Cross-component local workflows; real HTTP/PostgreSQL, no external identity proof."""
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4
import json
import pytest
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from backend.app.auth.models import AuthSession, PasswordCredential
from backend.app.auth.security import verify_password
from backend.app.database.models import (User, Product, UserSubscription, StockCheckAttempt,
    StockEvent, NotificationOutbox, AccountRole)
from backend.app.observations.execution import MockCheckExecutor
from backend.app.providers.models import ProductIdentity
from backend.app.scheduler.service import Scheduler
from backend.app.operations.diagnostics import inspect_target
from backend.tests.integration.backend_audit_support import audit_graph
from backend.tests.integration.test_auth_http import local_server, request
from backend.tests.integration.test_telegram_postgresql import telegram_graph, email_graph, observations, watch, restock, rows
from backend.tests.integration.test_settings_notifications import ready

pytestmark = pytest.mark.db_integration
PRODUCT = 'SIM-ORBIT-MOUSE'


def add(graph, base, who=0, product=PRODUCT):
    status, entry, _ = graph.call(base, '/api/watchlist', who, method='POST',
        payload={'product_id': product, 'label': 'Fictional Day 19 personal entry'})
    assert status == 201
    graph.remember_products()
    return entry['subscription_id']


def test_real_http_account_controls_shared_watchlist_restart_and_logout(audit_graph):
    graph = audit_graph
    with local_server(graph.databases.app_target.settings) as base:
        graph.register(base)
        own = add(graph, base)
        other = add(graph, base, 1)
        path = '/api/watchlist/' + own
        assert graph.call(base, path, method='PATCH', payload={'label': 'Owner renamed'})[1]['label'] == 'Owner renamed'
        for paused in (True, False):
            result = graph.call(base, path + '/tracking', method='PATCH', payload={'paused': paused, 'interval_seconds': 60})
            assert result[0] == 200 and result[1]['paused'] is paused
        with graph.databases.application.begin() as connection:
            connection.execute(update(User).where(User.id == graph.owners[2]).values(role=AccountRole.ADMIN))
        for who in (1, 2):
            for suffix in ('', '/tracking', '/latest-check', '/history', '/events'):
                foreign = graph.call(base, path + suffix, who)
                unknown = graph.call(base, '/api/watchlist/' + str(uuid4()) + suffix, who)
                assert foreign[0] == unknown[0] == 404 and foreign[1] == unknown[1]
        with Session(graph.databases.application) as session:
            assert session.get(PasswordCredential, graph.owners[0]).password_hash.startswith('$argon2id$')
            assert verify_password(session.get(PasswordCredential, graph.owners[0]).password_hash, graph.password)
            assert len(set(session.scalars(select(UserSubscription.product_id)))) == 1
        assert request(base, '/api/auth/me?access_token=' + graph.tokens[0])[0] == 401
        assert graph.call(base, '/api/watchlist', 1)[1]['items'][0]['subscription_id'] == other
    with local_server(graph.databases.app_target.settings) as base:
        assert graph.call(base, path)[1]['label'] == 'Owner renamed'
        assert graph.call(base, path + '/tracking')[1]['interval_seconds'] == 60
        assert graph.call(base, '/api/auth/logout', method='POST')[0] == 204
        assert graph.call(base, path)[0] == 401
        assert graph.call(base, '/api/watchlist', 1)[0] == 200
        assert graph.call(base, '/api/watchlist/' + other, 1, method='DELETE')[0] == 204


def test_real_http_event_time_outbox_late_subscription_unsubscribe_and_no_backfill(audit_graph):
    graph = audit_graph
    target = graph.databases.app_target
    executor = MockCheckExecutor(target)
    with local_server(target.settings) as base:
        graph.register(base)
        own = add(graph, base)
        other = add(graph, base, 1)
        assert graph.call(base, '/api/settings', 1, method='PATCH', payload={'notifications_enabled': False})[0] == 200
        for _ in range(3):
            executor.check(ProductIdentity('mock', PRODUCT))
        with Session(graph.databases.application) as session:
            events = session.scalars(select(StockEvent)).all()
            jobs = session.scalars(select(NotificationOutbox)).all()
            assert len(events) == 1 and len(jobs) == 1
            assert jobs[0].recipient_id == graph.owners[0] and jobs[0].channel == 'INTERNAL'
            first_event, first_job = events[0].id, jobs[0].id
            assert events[0].triggering_sequence == 3 and events[0].previous_sequence == 2
        late = add(graph, base, 2)
        assert graph.call(base, '/api/settings', 1, method='PATCH', payload={'notifications_enabled': True})[0] == 200
        # Newer settings/subscriptions cannot backfill this persisted event's audience.
        for who in (1, 2):
            assert graph.call(base, '/api/notifications', who)[1]['items'] == []
        assert graph.call(base, '/api/watchlist/' + own, method='DELETE')[0] == 204
        replacement = add(graph, base)
        assert replacement != own
        with Session(graph.databases.application) as session:
            job = session.get(NotificationOutbox, first_job)
            assert job.state == 'CANCELED' and job.subscription_id is None
            assert str(job.source_subscription_id) == own and job.event_id == first_event
            assert session.scalar(select(func.count()).select_from(Product)) == 1
        # The original fixture repeats its final AVAILABLE step. Later checks and
        # delete/re-add must not manufacture a second event or a newer audience.
        for _ in range(2):
            executor.check(ProductIdentity('mock', PRODUCT))
        with Session(graph.databases.application) as session:
            assert session.scalar(select(func.count()).select_from(StockEvent)) == 1
            later = session.scalars(select(NotificationOutbox).where(NotificationOutbox.event_id != first_event)).all()
            assert later == []
            assert session.scalar(select(func.count()).select_from(NotificationOutbox)) == 1
            assert session.get(NotificationOutbox, first_job).delivered_at is None
        assert graph.call(base, '/api/watchlist/' + other + '/events', 1)[0] == 200
        assert graph.call(base, '/api/watchlist/' + late + '/history', 2)[0] == 200


@pytest.mark.parametrize('channel', ['EMAIL', 'TELEGRAM'])
@pytest.mark.parametrize('stage', ['claimed', 'started', 'accepted'])
def test_channel_history_survives_unsubscribe_and_readd_without_replay(telegram_graph, channel, stage):
    from backend.app.database.models import NotificationDeliveryAttempt
    from backend.app.notification_delivery.service import LeaseService
    from backend.app.notification_delivery.contracts import Outcome
    from backend.app.notification_delivery.runner import submit
    from backend.app.email_delivery.transport import LocalEmailSink
    from backend.app.telegram.transport import LocalTelegramSink
    w, own_entry, other_entry = telegram_graph
    ready(w)  # Existing explicit TEST_ONLY proof seam, never real contact verification.
    restock(w)
    own_job = next(row for row in rows(w) if row.recipient_id == w.users[0] and row.channel == channel)
    service = LeaseService(w.databases.app_target)
    ticket = next(ticket for ticket in service.claim(channel, limit=20) if ticket.job_id == own_job.id)
    if stage != 'claimed':
        dispatch = service.begin(ticket)
        assert dispatch is not None
        if stage == 'accepted':
            sink = LocalEmailSink() if channel == 'EMAIL' else LocalTelegramSink()
            assert submit(channel, sink, dispatch.message) is Outcome.ACCEPTED
            assert service.acknowledge(ticket, Outcome.ACCEPTED)['state'] == 'TEST_ACCEPTED'
    before = {row.id for row in rows(w)}
    assert w.call('delete', '/api/watchlist/' + own_entry['subscription_id']).status_code == 204
    replacement = w.add(product='SIM-ORBIT-MOUSE')
    assert replacement.status_code == 201 and replacement.json()['subscription_id'] != own_entry['subscription_id']
    saved = next(row for row in rows(w) if row.id == own_job.id)
    assert saved.subscription_id is None and saved.source_subscription_id == UUID(own_entry['subscription_id'])
    assert saved.state == ('TEST_ACCEPTED' if stage == 'accepted' else 'CANCELED')
    assert saved.claim_digest is None and saved.delivered_at is None
    evidence = [row for row in rows(w, NotificationDeliveryAttempt) if row.outbox_id == own_job.id]
    assert len(evidence) == int(stage != 'claimed')
    if stage == 'started':
        assert evidence[0].outcome == 'TEST_AUTHORIZATION_REVOKED'
    elif stage == 'accepted':
        assert evidence[0].outcome == 'TEST_ACCEPTED'
    # A stale old acknowledgment cannot authorize the replacement subscription.
    service.acknowledge(ticket, Outcome.ACCEPTED)
    assert service.begin(ticket) is None
    assert {row.id for row in rows(w)} == before
    assert w.call('get', '/api/watchlist/' + other_entry['subscription_id'], who=1).status_code == 200
    assert len(rows(w, StockEvent)) == 1


def test_scheduler_deactivation_and_readonly_operations_preserve_other_users(audit_graph):
    graph = audit_graph
    target = graph.databases.app_target
    with local_server(target.settings) as base:
        graph.register(base)
        ids = [add(graph, base, who) for who in range(3)]
        assert graph.call(base, '/api/watchlist/' + ids[2] + '/tracking', 2,
                          method='PATCH', payload={'paused': True})[0] == 200
        future = datetime.now(UTC) + timedelta(seconds=10)
        cycle = Scheduler(target, batch_size=3, clock=lambda: future).cycle()
        assert cycle.persisted_checks == 1 and cycle.distinct_products_processed == 1
        before = inspect_target(target, 'status')
        assert before['scheduler']['worker_liveness'] == before['notifications']['worker_liveness'] == 'UNKNOWN'
        assert inspect_target(target, 'retention')['deletions_planned'] == 0
        with Session(graph.databases.application) as session:
            assert session.scalar(select(func.count()).select_from(StockCheckAttempt)) == 1
            assert session.scalar(select(func.count()).select_from(NotificationOutbox)) == 0
        assert graph.call(base, '/api/auth/deactivate', method='POST', payload={
            'current_password': graph.password, 'confirmation': 'DEACTIVATE'})[0] == 204
        assert graph.call(base, '/api/auth/me')[0] == 401
        assert graph.call(base, '/api/auth/me', 1)[0] == 200
        later = future + timedelta(hours=1)
        assert Scheduler(target, batch_size=3, clock=lambda: later).cycle().persisted_checks == 1
        with Session(graph.databases.application) as session:
            subscriptions = {s.user_id: s for s in session.scalars(select(UserSubscription))}
            assert subscriptions[graph.owners[0]].next_check_at < subscriptions[graph.owners[1]].next_check_at
            assert subscriptions[graph.owners[2]].status == 'PAUSED'
            assert session.scalar(select(func.count()).select_from(StockCheckAttempt)) == 2
            assert session.scalar(select(func.count()).select_from(Product)) == 1
