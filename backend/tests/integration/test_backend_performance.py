"""Finite local measurements, serialized with all other PostgreSQL fixtures."""
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
import json
import math
from pathlib import Path
from threading import Lock
from time import perf_counter
from uuid import UUID

import pytest
from sqlalchemy import event, func, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.pool import Pool
from sqlalchemy.orm import Session

from backend.app.auth.security import token_digest
from backend.app.database.models import Product, StockCheckAttempt, StockEvent, NotificationOutbox
from backend.app.observations.execution import MockCheckExecutor
from backend.app.providers.models import ProductIdentity
from backend.app.scheduler.service import Scheduler
from backend.app.operations.diagnostics import inspect_target
from backend.tests.integration.backend_audit_support import audit_graph
from backend.tests.integration.test_auth_http import local_server, request
from backend.tests.integration.test_email_postgresql import email_graph, observations, watch, restock, rows

pytestmark = pytest.mark.db_integration
ROOT = Path(__file__).resolve().parents[3]
PRODUCTS = ('SIM-COMET-BEACON', 'SIM-NEBULA-KEYBOARD', 'SIM-ORBIT-MOUSE')


class Measurements:
    def __init__(self):
        self.started = perf_counter()
        self.samples = defaultdict(list)
        self.lock = Lock()

    def run(self, name, action):
        assert perf_counter() - self.started < 120, 'Cooperative benchmark duration budget exhausted.'
        started = perf_counter()
        result = action()
        elapsed = 1000 * (perf_counter() - started)
        with self.lock:
            self.samples[name].append(elapsed)
        assert sum(len(v) for v in self.samples.values()) <= 150, 'Benchmark operation budget exhausted.'
        return result

    def save(self, name, **details):
        elapsed = perf_counter() - self.started
        assert elapsed < 120, 'Cooperative benchmark duration budget exhausted.'
        summary = {}
        for operation, samples in self.samples.items():
            ordered = sorted(samples)
            summary[operation] = {'count': len(samples), 'min_ms': round(min(samples), 3),
                'p50_ms': round(ordered[math.ceil(.5 * len(samples)) - 1], 3),
                'p95_ms': round(ordered[math.ceil(.95 * len(samples)) - 1], 3),
                'max_ms': round(max(samples), 3), 'samples_ms': [round(n, 3) for n in samples]}
        result = {'seconds': round(elapsed, 3), 'operation_count': sum(len(v) for v in self.samples.values()),
            'budget': {'seconds': 120, 'operations': 150, 'concurrency': 4},
            'budget_is_cooperative_not_process_preemption': True, 'operations': summary, **details}
        destination = ROOT / '.day1'
        destination.mkdir(exist_ok=True)
        (destination / name).write_text(json.dumps(result, indent=2), encoding='utf-8')


@contextmanager
def parent_database_metrics():
    """Only this parent process, not the independent HTTP server's connection pool."""
    lock = Lock()
    active = set()
    metrics = {'checkouts': 0, 'checkins': 0, 'peak_checked_out': 0, 'statement_verbs': Counter()}

    def checkout(connection, record, proxy):
        with lock:
            active.add(id(record)); metrics['checkouts'] += 1
            metrics['peak_checked_out'] = max(metrics['peak_checked_out'], len(active))

    def checkin(connection, record):
        with lock:
            active.discard(id(record)); metrics['checkins'] += 1

    def statement(connection, cursor, sql, params, context, many):
        with lock:
            metrics['statement_verbs'][sql.lstrip().split(None, 1)[0].upper()] += 1

    def begin(connection):
        connection.exec_driver_sql("SET LOCAL lock_timeout = '2s'")
        connection.exec_driver_sql("SET LOCAL statement_timeout = '10s'")

    hooks = [(Pool, 'checkout', checkout), (Pool, 'checkin', checkin),
             (Engine, 'before_cursor_execute', statement), (Engine, 'begin', begin)]
    for target, name, function in hooks:
        event.listen(target, name, function)
    try:
        yield metrics, active
    finally:
        for target, name, function in reversed(hooks):
            event.remove(target, name, function)
        assert not active, 'Parent process retained a checked-out connection after measured work.'


def plan_nodes(plan):
    allowed = ('Node Type', 'Relation Name', 'Index Name', 'Plan Rows', 'Total Cost')
    return [{key: plan[key] for key in allowed if key in plan},
            *[node for child in plan.get('Plans', []) for node in plan_nodes(child)]]


def test_bounded_http_shared_product_scheduler_and_query_measurements(audit_graph):
    graph = audit_graph
    target = graph.databases.app_target
    measured = Measurements()
    plans = {}
    with local_server(target.settings) as base:
        for email in graph.emails:
            status, account, _ = measured.run('register_http', lambda: request(base, '/api/auth/register',
                method='POST', payload={'email': email, 'password': graph.password}))
            assert status == 201
            graph.owners.append(UUID(account['id']))
            status, issued, _ = measured.run('login_http_sequential', lambda: request(base, '/api/auth/login',
                method='POST', payload={'email': email, 'password': graph.password}))
            assert status == 200
            graph.tokens.append(issued['access_token'])
        subscriptions = []
        for who in range(3):
            for product in PRODUCTS:
                status, entry, _ = measured.run('watchlist_add_http', lambda: graph.call(base, '/api/watchlist', who,
                    method='POST', payload={'product_id': product}))
                assert status == 201
                subscriptions.append((who, entry['subscription_id']))
                graph.remember_products()
        for who in range(3):
            for _ in range(2):
                assert measured.run('watchlist_read_http_sequential', lambda: graph.call(base, '/api/watchlist', who))[0] == 200
                assert measured.run('session_validation_http_sequential', lambda: graph.call(base, '/api/auth/me', who))[0] == 200
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = [pool.submit(measured.run, 'watchlist_read_http_concurrent',
                lambda who=who: graph.call(base, '/api/watchlist', who)) for who in range(3) for _ in range(4)]
            assert all(future.result(timeout=20)[0] == 200 for future in futures)
        with ThreadPoolExecutor(max_workers=3) as pool:
            futures = [pool.submit(measured.run, 'login_http_concurrent', lambda email=email: request(base,
                '/api/auth/login', method='POST', payload={'email': email, 'password': graph.password})) for email in graph.emails]
            assert all(future.result(timeout=20)[0] == 200 for future in futures)
        for who, subscription in subscriptions:
            assert measured.run('watchlist_update_http', lambda: graph.call(base, '/api/watchlist/' + subscription,
                who, method='PATCH', payload={'label': 'Bounded fictional measurement'}))[0] == 200
        with parent_database_metrics() as (metrics, active):
            executor = MockCheckExecutor(target)
            for product in PRODUCTS:
                measured.run('mock_observation_transaction', lambda: executor.check(ProductIdentity('mock', product)))
            with ThreadPoolExecutor(max_workers=3) as pool:
                futures = [pool.submit(measured.run, 'mock_observation_concurrent',
                    lambda product=product: executor.check(ProductIdentity('mock', product))) for product in PRODUCTS]
                assert all(future.result(timeout=20).simulated for future in futures)
            instant = datetime.now(UTC) + timedelta(seconds=10)
            cycle = measured.run('scheduler_shared_cycle', lambda: Scheduler(target, batch_size=3, clock=lambda: instant).cycle())
            assert cycle.persisted_checks == 3 and cycle.distinct_products_processed == 3
            for action in ('database', 'scheduler', 'notifications', 'retention'):
                for _ in range(3):
                    measured.run('operations_' + action, lambda: inspect_target(target, action))
            with Session(graph.databases.application) as session:
                assert session.scalar(select(func.count()).select_from(Product)) == 3
                assert session.scalar(select(func.count()).select_from(StockCheckAttempt)) == 9
                assert session.scalar(select(func.count()).select_from(StockEvent)) == 1
                assert session.scalar(select(func.count()).select_from(NotificationOutbox)) == 3
            queries = {
                'session_digest': ('SELECT id FROM stocktracker.auth_sessions WHERE token_digest=:value', token_digest(graph.tokens[0])),
                'owned_watchlist': ('SELECT id FROM stocktracker.user_subscriptions WHERE user_id=:value ORDER BY created_at,id LIMIT 6', graph.owners[0]),
                'event_history': ('SELECT id FROM stocktracker.stock_events WHERE product_id=:value ORDER BY triggering_sequence DESC,id DESC LIMIT 21', next(iter(graph.products))),
            }
            with graph.databases.application.connect() as connection:
                connection.exec_driver_sql('SET TRANSACTION READ ONLY')
                for name, (query, value) in queries.items():
                    plan = connection.execute(text('EXPLAIN (FORMAT JSON) ' + query), {'value': value}).scalar_one()
                    plans[name] = plan_nodes(plan[0]['Plan'])
        assert metrics['checkouts'] == metrics['checkins'] and not active
        for who, subscription in subscriptions:
            assert measured.run('watchlist_delete_http', lambda: graph.call(base, '/api/watchlist/' + subscription,
                who, method='DELETE'))[0] == 204
    measured.save('day19-performance-http.json', users=3, products=3, subscriptions=9,
        parent_process_database_metrics=metrics, http_child_pool_metrics='NOT_INSTRUMENTED',
        non_executing_explain=plans, external_requests=0)


def test_bounded_local_channel_claim_begin_sink_acknowledgment(email_graph):
    from backend.app.notification_delivery.service import LeaseService
    from backend.app.notification_delivery.contracts import Outcome
    from backend.app.email_delivery.transport import LocalEmailSink
    from backend.app.database.models import NotificationDeliveryAttempt, EmailTestAttempt
    w, a, b = email_graph
    measured = Measurements()
    restock(w)
    service = LeaseService(w.databases.app_target)
    sink = LocalEmailSink()
    with parent_database_metrics() as (metrics, active):
        tickets = measured.run('claim_two_recipients', lambda: service.claim('EMAIL', limit=2))
        assert len(tickets) == 2
        for ticket in tickets:
            dispatch = measured.run('begin_transaction', lambda: service.begin(ticket))
            assert dispatch is not None and not active
            measured.run('disconnected_local_sink', lambda: sink.submit(dispatch.message))
            assert not active
            result = measured.run('acknowledge_transaction', lambda: service.acknowledge(ticket, Outcome.ACCEPTED))
            assert result == {'status': 'ACKNOWLEDGED', 'state': 'TEST_ACCEPTED'}
    assert metrics['checkouts'] == metrics['checkins'] and len(sink.messages) == 2
    assert len(rows(w, NotificationDeliveryAttempt)) == len(rows(w, EmailTestAttempt)) == 2
    assert all(row.delivered_at is None for row in rows(w))
    measured.save('day19-performance-delivery.json', users=2, fictional_email_recipients=2,
        parent_process_database_metrics=metrics, external_requests=0, externally_delivered=0)
