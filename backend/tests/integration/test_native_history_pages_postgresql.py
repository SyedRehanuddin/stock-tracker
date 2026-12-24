"""Large synthetic native receipts, only in the existing guarded test database."""
from datetime import timedelta
from decimal import Decimal
import time
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, event, func, select, text, update
from sqlalchemy.engine import Engine

from backend.app.browser.security import SESSION_COOKIE
from backend.app.database import models as db
from backend.app.events.tracking_models import TrackingAlertDecision as Decision
from backend.app.real_checks.models import RealCheckJob as Job
from backend.app.real_checks.one_shot_models import ClairOneShotAuthorization as Authorization
from backend.tests.integration.test_saved_watchlist_history_postgresql import private_client
from backend.tests.integration.test_clair_tracking_postgresql import native
from backend.tests.integration.test_clair_one_shot_postgresql import shot
from backend.tests.integration.test_amazon_onboarding_postgresql import amazon
from backend.tests.integration.test_watchlist_postgresql import watch
from backend.tests.integration.test_provider_quotas_postgresql import quota
from backend.tests.integration.test_clair_usd_postgresql import usd_wire
from backend.tests.integration.test_recurring_checks_postgresql import local_database_only

pytestmark = pytest.mark.db_integration


def populate(w, count):
    """Clone actual guarded fixture provenance, with no simulated native HTTP app."""
    assert w.databases.app_target.database == 'stocktracker_v2_test'
    w.run_native_fixture(4299)
    with w.databases.migration.begin() as c:
        seed = dict(c.execute(select(db.StockCheckAttempt.__table__).where(db.StockCheckAttempt.stream_id == w.stream)).mappings().one())
        job = dict(c.execute(select(Job.__table__).where(Job.id == seed['real_job_id'])).mappings().one())
        auth = dict(c.execute(select(Authorization.__table__).where(Authorization.job_id == job['id'])).mappings().one())
        decision = dict(c.execute(select(Decision.__table__).where(Decision.stream_id == w.stream)).mappings().one())
        jobs, auths, attempts, decisions = [], [], [], []
        for sequence in range(2, count+1):
            jid, oid = uuid4(), uuid4()
            delta = timedelta(seconds=sequence)
            jobs.append(dict(job, id=jid, request_id=uuid4(), cycle_number=sequence+100))
            auths.append(dict(auth, job_id=jid))
            amount = Decimal('1.000001') if sequence == 2 else Decimal('999999.999999') if sequence == 3 else Decimal('4299')
            attempts.append(dict(seed, id=oid, real_job_id=jid, stream_sequence=sequence,
                check_started_at=seed['check_started_at']+delta, check_completed_at=seed['check_completed_at']+delta,
                observed_at=seed['observed_at']+delta, price_amount=amount))
            decisions.append(dict(decision, id=uuid4(), triggering_observation_id=oid, triggering_sequence=sequence))
        for table, rows in [(Job, jobs), (Authorization, auths), (db.StockCheckAttempt, attempts), (Decision, decisions)]:
            for index in range(0, len(rows), 500):
                c.execute(table.__table__.insert(), rows[index:index+500])
    return seed


def history_url(w):
    return f'/api/watchlist/{w.sub}/clair-private/history-pages?stream_id={w.stream}'


def decision_url(w):
    return f'/api/watchlist/{w.sub}/clair-private/streams/{w.stream}/alert-decision-pages'


@pytest.mark.parametrize('count', [501, 1000, 5000])
def test_large_history_is_bounded_exact_and_browsable_both_directions(native, count):
    w = native
    populate(w, count)
    queries = []
    statements = []
    def capture(conn, cursor, statement, parameters, context, many):
        queries.append(statement)
        statements.append((statement, parameters))
    with private_client(w) as client:
        client.cookies.set(SESSION_COOKIE, w.watch.tokens[0])
        event.listen(Engine, 'before_cursor_execute', capture)
        started = time.monotonic()
        try:
            response = client.get(history_url(w))
            elapsed = time.monotonic()-started
        finally:
            event.remove(Engine, 'before_cursor_execute', capture)
        assert response.status_code == 200, response.text
        first = response.json()
        assert len(response.content) <= 131072
        assert len(first['items']) == 100
        assert [item['sequence'] for item in first['items']] == list(range(count-99, count+1))
        assert first['extrema'] == dict(lowest={'amount': '1.000001', 'currency': 'INR'},
            highest={'amount': '999999.999999', 'currency': 'INR'}, price_count=count, observation_count=count)
        assert first['latest_point']['sequence'] == first['last_successful_price_point']['sequence'] == count
        assert first['last_successful_point']['sequence'] == count
        assert first['previous_cursor'] is None and first['next_cursor']
        assert 1 <= len(queries) <= 64
        assert not any('OFFSET' in sql.upper() for sql in queries)
        if count == 5000:
            with w.databases.application.connect() as connection:
                for statement, parameters in statements:
                    if ('ORDER BY stocktracker.stock_check_attempts.stream_sequence DESC' in statement
                            and 'LIMIT' in statement):
                        plan = list(connection.exec_driver_sql('EXPLAIN (ANALYZE, BUFFERS) '+statement, parameters))
                        for row in plan: print('history-page-plan', row[0])
        second_response = client.get(history_url(w), params={'stream_id': str(w.stream), 'cursor': first['next_cursor']})
        assert second_response.status_code == 200, second_response.text
        second = second_response.json()
        assert second['items'][-1]['sequence'] == count-100
        assert second['extrema'] == first['extrema']
        assert second['snapshot_expires_at'] == first['snapshot_expires_at']
        back = client.get(history_url(w), params={'stream_id': str(w.stream), 'cursor': second['previous_cursor']}).json()
        assert back['items'] == first['items'] and back['previous_cursor'] is None
        decision_statements = []
        def decision_capture(conn, cursor, statement, parameters, context, many):
            decision_statements.append((statement, parameters))
        event.listen(Engine, 'before_cursor_execute', decision_capture)
        try:
            decisions = client.get(decision_url(w))
        finally:
            event.remove(Engine, 'before_cursor_execute', decision_capture)
        assert decisions.status_code == 200, decisions.text
        assert [item['triggering_sequence'] for item in decisions.json()['items']] == list(range(count-99, count+1))
        assert len(decisions.content) <= 131072
        if count == 5000:
            with w.databases.application.connect() as connection:
                for statement, parameters in decision_statements:
                    if ('ORDER BY stocktracker.stock_check_attempts.stream_sequence DESC' in statement
                            and 'LIMIT' in statement):
                        plan = list(connection.exec_driver_sql('EXPLAIN (ANALYZE, BUFFERS) '+statement, parameters))
                        for row in plan: print('decision-page-plan', row[0])
            for endpoint, first_page, key in [(history_url(w), first, 'sequence'),
                    (decision_url(w), decisions.json(), 'triggering_sequence')]:
                page, sequences = first_page, []
                while True:
                    sequences.extend(item[key] for item in page['items'])
                    if not page['next_cursor']:
                        break
                    params = {'cursor': page['next_cursor']}
                    if key == 'sequence': params['stream_id'] = str(w.stream)
                    response_page = client.get(endpoint, params=params)
                    assert response_page.status_code == 200, response_page.text
                    page = response_page.json()
                assert sorted(sequences) == list(range(1, count+1))
                assert len(set(sequences)) == count
                assert page['next_cursor'] is None
                # Return from the oldest page to the newest without a client stack.
                while page['previous_cursor']:
                    params = {'cursor': page['previous_cursor']}
                    if key == 'sequence': params['stream_id'] = str(w.stream)
                    response_page = client.get(endpoint, params=params)
                    assert response_page.status_code == 200, response_page.text
                    page = response_page.json()
                assert page['items'] == first_page['items']
    print(f'large-native count={count} statements={len(queries)} first-page-seconds={elapsed:.3f} bytes={len(response.content)}')


def test_snapshot_keeps_gaps_and_excludes_late_observations_and_old_sequence_decisions(native):
    w = native
    seed = populate(w, 501)
    with w.databases.migration.begin() as c:
        c.execute(update(db.StockCheckAttempt).where(db.StockCheckAttempt.stream_id == w.stream,
            db.StockCheckAttempt.stream_sequence == 2).values(observed_at=seed['check_started_at']-timedelta(seconds=1)))
        c.execute(update(db.StockCheckAttempt).where(db.StockCheckAttempt.stream_id == w.stream,
            db.StockCheckAttempt.stream_sequence == 500).values(price_amount=None, price_currency=None))
        c.execute(update(db.StockCheckAttempt).where(db.StockCheckAttempt.stream_id == w.stream,
            db.StockCheckAttempt.stream_sequence == 501).values(availability='UNKNOWN', error_code='TIMEOUT',
                observed_at=None, price_amount=None, price_currency=None, reference_price_amount=None,
                reference_price_currency=None, reference_price_kind=None))
        late = dict(c.execute(select(Decision.__table__).where(Decision.stream_id == w.stream,
            Decision.triggering_sequence == 300)).mappings().one())
        c.execute(delete(Decision).where(Decision.id == late['id']))
    with w.databases.migration.connect() as late_connection, private_client(w) as client:
        pending = late_connection.begin()
        late_connection.execute(Decision.__table__.insert().values(**late))
        job = dict(late_connection.execute(select(Job.__table__).where(Job.id == seed['real_job_id'])).mappings().one())
        authorization = dict(late_connection.execute(select(Authorization.__table__).where(Authorization.job_id == job['id'])).mappings().one())
        job_id = uuid4()
        late_connection.execute(Job.__table__.insert().values(**dict(job, id=job_id, request_id=uuid4(), cycle_number=10000)))
        late_connection.execute(Authorization.__table__.insert().values(**dict(authorization, job_id=job_id)))
        late_connection.execute(db.StockCheckAttempt.__table__.insert().values(**dict(seed, id=uuid4(), real_job_id=job_id,
            stream_sequence=502, check_started_at=seed['check_started_at']+timedelta(seconds=1000),
            check_completed_at=seed['check_completed_at']+timedelta(seconds=1000), observed_at=seed['observed_at']+timedelta(seconds=1000))))
        client.cookies.set(SESSION_COOKIE, w.watch.tokens[0])
        first = client.get(history_url(w)).json()
        decfirst = client.get(decision_url(w)).json()
        assert first['latest_point']['gap_reason'] == 'UNKNOWN'
        assert first['last_successful_point']['sequence'] == 500
        assert first['last_successful_price_point']['sequence'] == 499
        assert first['extrema']['price_count'] == 498
        assert first['extrema']['lowest']['amount'] == '4299'
        pending.commit()
        # Both inserts began before the first page and commit afterwards. The
        # decision deliberately retains an old created_at; MVCC pins it out.
        pages, cursor = [], decfirst['next_cursor']
        while cursor:
            response = client.get(decision_url(w), params={'cursor': cursor})
            assert response.status_code == 200, response.text
            page = response.json(); pages.extend(page['items']); cursor = page['next_cursor']
        assert 300 not in [item['triggering_sequence'] for item in pages]
        fresh = client.get(history_url(w)).json()
        assert fresh['snapshot_sequence'] == fresh['extrema']['observation_count'] == 502
        cursor = first['next_cursor']
        all_points = list(first['items'])
        while cursor:
            page = client.get(history_url(w), params={'stream_id': str(w.stream), 'cursor': cursor}).json()
            assert page['extrema'] == first['extrema']
            assert page['snapshot_sequence'] == 501
            all_points.extend(page['items'])
            cursor = page['next_cursor']
        assert next(item for item in all_points if item['sequence'] == 2)['gap_reason'] == 'INVALID_EVIDENCE'


def test_native_pages_recheck_owner_and_reject_context_cursor_and_legacy_overflow(native):
    w = native
    populate(w, 501)
    with private_client(w) as client:
        client.cookies.set(SESSION_COOKIE, w.watch.tokens[0])
        first = client.get(history_url(w)).json()
        assert client.get(history_url(w), params={'stream_id': str(w.stream), 'cursor': first['next_cursor'], 'limit': 1}).status_code == 422
        assert client.get(decision_url(w), params={'cursor': first['next_cursor']}).status_code == 422
        assert client.get(history_url(w)+'&limit=100&limit=100').status_code == 422
        assert client.get(history_url(w).replace('history-pages', 'history')).status_code == 413
        client.cookies.set(SESSION_COOKIE, w.watch.tokens[1])
        assert client.get(history_url(w), params={'stream_id': str(w.stream), 'cursor': first['next_cursor']}).status_code == 404


@pytest.mark.parametrize('endpoint', ['history', 'decisions'])
@pytest.mark.parametrize('mutation', ['revoke', 'unsubscribe'])
def test_private_page_rechecks_live_authorization_after_queries(native, endpoint, mutation):
    from backend.app.auth.models import AuthSession
    from backend.app.watchlist.service import WatchlistService
    w = native
    populate(w, 2)
    changed = False
    def change_after_query(conn, cursor, statement, parameters, context, many):
        nonlocal changed
        marker = 'AS observation_count' if endpoint == 'history' else 'ORDER BY stocktracker.stock_check_attempts.stream_sequence'
        if changed or marker not in statement:
            return
        changed = True
        if mutation == 'unsubscribe':
            WatchlistService(w.auth, lambda: None).remove(w.watch.tokens[0], w.sub)
        else:
            with w.databases.migration.begin() as connection:
                connection.execute(update(AuthSession).where(AuthSession.user_id == w.watch.users[0]).values(revoked_at=func.clock_timestamp()))
    with private_client(w) as client:
        client.cookies.set(SESSION_COOKIE, w.watch.tokens[0])
        event.listen(Engine, 'after_cursor_execute', change_after_query)
        try:
            response = client.get(history_url(w) if endpoint == 'history' else decision_url(w))
        finally:
            event.remove(Engine, 'after_cursor_execute', change_after_query)
        assert changed
        assert response.status_code == (401 if mutation == 'revoke' else 404), response.text
        assert 'items' not in response.json()


def test_aggregate_validation_matches_gaps_and_rejects_cross_page_chronology(native):
    w = native
    seed = populate(w, 501)
    with w.databases.migration.begin() as connection:
        connection.execute(update(db.StockCheckAttempt).where(db.StockCheckAttempt.stream_id == w.stream,
            db.StockCheckAttempt.stream_sequence == 2).values(source_product_name='\t\u2003'))
    with private_client(w) as client:
        client.cookies.set(SESSION_COOKIE, w.watch.tokens[0])
        response = client.get(history_url(w))
        assert response.status_code == 200, response.text
        assert response.json()['extrema']['price_count'] == 500
        assert response.json()['extrema']['lowest']['amount'] == '4299'
        with w.databases.migration.begin() as connection:
            connection.execute(update(db.StockCheckAttempt).where(db.StockCheckAttempt.stream_id == w.stream,
                db.StockCheckAttempt.stream_sequence == 2).values(check_started_at=seed['check_started_at']-timedelta(seconds=1)))
        assert client.get(history_url(w)).status_code == 503


def test_maximum_sequence_is_not_lost_and_cursor_expiry_is_rechecked(native, monkeypatch):
    from backend.app.observations.tracking import MAX_SEQUENCE
    from backend.app.real_checks import private_pages
    w = native
    populate(w, 2)
    with private_client(w) as client:
        client.cookies.set(SESSION_COOKIE, w.watch.tokens[0])
        first = client.get(history_url(w)+'&limit=1').json()
        now = private_pages.time.time()
        with monkeypatch.context() as context:
            context.setattr(private_pages.time, 'time', lambda: now+901)
            assert client.get(history_url(w)+'&limit=1&cursor='+first['next_cursor']).status_code == 422
        with w.databases.migration.begin() as connection:
            connection.execute(delete(Decision).where(Decision.stream_id == w.stream))
            connection.execute(update(db.StockCheckAttempt).where(db.StockCheckAttempt.stream_id == w.stream,
                db.StockCheckAttempt.stream_sequence == 2).values(stream_sequence=MAX_SEQUENCE))
        page = client.get(history_url(w)).json()
        assert page['items'][-1]['sequence'] == MAX_SEQUENCE
        assert page['snapshot_sequence'] == MAX_SEQUENCE


@pytest.mark.parametrize('endpoint', ['history', 'decisions'])
@pytest.mark.parametrize('scenario', ['shared', 'admin', 'expired'])
def test_page_endpoint_shared_ownership_admin_and_expired_session(native, endpoint, scenario):
    from backend.app.auth.models import AuthSession
    w = native
    populate(w, 2)
    url = history_url(w) if endpoint == 'history' else decision_url(w)
    with private_client(w) as client:
        client.cookies.set(SESSION_COOKIE, w.watch.tokens[0])
        assert len(client.get(url).json()['items']) == 2
        if scenario == 'expired':
            with w.databases.migration.begin() as c:
                c.execute(update(AuthSession).where(AuthSession.user_id == w.watch.users[0]).values(
                    created_at=func.now()-text("interval '2 hours'"),
                    expires_at=func.now()-text("interval '1 hour'")))
            denied = client.get(url)
            assert denied.status_code == 401 and 'items' not in denied.json()
            return
        if scenario == 'admin':
            with w.databases.migration.begin() as c:
                c.execute(update(db.User).where(db.User.id == w.watch.users[1]).values(role='ADMIN'))
        else:
            added = w.watch.call('post', '/api/watchlist/amazon', who=1,
                json={'input':'B0GQTSHLLR','country':'in','pin':'700001'})
            assert added.status_code == 201, added.text
            subscription = UUID(added.json()['subscription_id'])
            with w.databases.application.connect() as c:
                assert c.scalar(select(db.UserSubscription.product_id).where(
                    db.UserSubscription.id == subscription)) == c.scalar(select(db.ObservationStream.product_id).where(
                        db.ObservationStream.id == w.stream))
        client.cookies.set(SESSION_COOKIE, w.watch.tokens[1])
        denied = client.get(url)
        assert denied.status_code == 404 and 'items' not in denied.json()
        if scenario == 'shared':
            own = client.get(url.replace(str(w.sub), str(subscription)))
            assert own.status_code == 200, own.text
            assert own.json()['items'] == [] and own.json()['snapshot_sequence'] == 0
            if endpoint == 'history':
                assert own.json()['extrema'] == dict(lowest=None,highest=None,price_count=0,observation_count=0)


@pytest.mark.parametrize('operation', ['snapshot', 'decision'])
def test_sparse_statistics_do_not_require_full_snapshot_or_recipient_scans(native, monkeypatch, operation):
    """Measure rows examined, rather than relying on a machine-speed threshold."""
    w = native
    assert w.databases.migration_target.database == 'stocktracker_v2_test'
    original = w.run_native_fixture
    def seed(*args, **kwargs):
        result = original(*args, **kwargs)
        with w.databases.migration.begin() as c:
            for table in ['stock_check_attempts', 'real_check_jobs', 'clair_one_shot_authorizations', 'tracking_alert_decisions']:
                c.execute(text('ANALYZE stocktracker.' + table))
        return result
    monkeypatch.setattr(w, 'run_native_fixture', seed)
    populate(w, 5000)
    statements = []
    def capture(conn, cursor, statement, parameters, context, many):
        statements.append((statement, parameters))
    with private_client(w) as client:
        client.cookies.set(SESSION_COOKIE, w.watch.tokens[0])
        event.listen(Engine, 'before_cursor_execute', capture)
        try:
            result = client.get(history_url(w) if operation == 'snapshot' else decision_url(w))
        finally:
            event.remove(Engine, 'before_cursor_execute', capture)
        assert result.status_code == 200, result.text
    if operation == 'snapshot':
        selected = [(sql, params) for sql, params in statements if
            'max(stocktracker.stock_check_attempts.stream_sequence)' in sql or
            sql.startswith('SELECT stocktracker.stock_check_attempts.stream_sequence \nFROM') and 'tracking_alert_decisions' not in sql]
    else:
        selected = [(sql, params) for sql, params in statements if 'JOIN LATERAL' in sql and
            sql.startswith('SELECT anon_') and 'ORDER BY stocktracker.stock_check_attempts.stream_sequence DESC' in sql]
    assert len(selected) == 1, 'Exactly one matching read must be inspected.'
    sql, params = selected[0]
    with w.databases.application.begin() as c:
        c.execute(text('SET TRANSACTION READ ONLY'))
        c.execute(text("SET LOCAL statement_timeout='3s'"))
        plan = c.exec_driver_sql('EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) ' + sql, params).scalar_one()[0]['Plan']
    def nodes(plan):
        yield plan
        for child in plan.get('Plans', []):
            yield from nodes(child)
    if operation == 'snapshot':
        assert plan['Node Type'] == 'Limit', 'Snapshot high-water selection must be a one-row seek, not a joined aggregate.'
        examined = [node for node in nodes(plan) if node.get('Relation Name') in
            {'stock_check_attempts', 'real_check_jobs', 'clair_one_shot_authorizations'}]
        assert examined
        assert max((node['Actual Rows'] + node.get('Rows Removed by Filter', 0)) * node['Actual Loops']
            for node in examined) <= 3, 'An all-owned snapshot should not examine the entire history.'
        stats = [(statement, parameters) for statement, parameters in statements if 'AS observation_count' in statement]
        assert len(stats) == 1
        with w.databases.application.begin() as c:
            c.execute(text('SET TRANSACTION READ ONLY'))
            c.execute(text("SET LOCAL statement_timeout='3s'"))
            stats_plan = c.exec_driver_sql('EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) ' + stats[0][0], stats[0][1]).scalar_one()[0]['Plan']
        full_scan = [node for node in nodes(stats_plan) if node.get('Relation Name') in
            {'stock_check_attempts', 'real_check_jobs', 'clair_one_shot_authorizations'}]
        assert full_scan
        assert max((node['Actual Rows'] + node.get('Rows Removed by Filter', 0)) * node['Actual Loops']
            for node in full_scan) <= 5003, 'Full statistics may scan the snapshot once, not once per receipt.'
    else:
        examined = [node for node in nodes(plan) if node.get('Relation Name') == 'tracking_alert_decisions']
        assert examined
        assert all(node['Actual Rows'] + node.get('Rows Removed by Filter', 0) <= 1 for node in examined), \
            'Each observation must probe its unique decision identity rather than scan recipient history.'
        assert any('triggering_observation_id' in node.get('Index Cond', '') for node in examined), \
            'The existing unique observation identity should bound each decision lookup.'


@pytest.mark.parametrize('blocked', ['unconsented', 'fixture'])
def test_snapshot_seek_skips_newer_ineligible_observations(native, blocked):
    w = native
    populate(w, 501)
    with w.databases.migration.begin() as c:
        newer = select(db.StockCheckAttempt.real_job_id).where(db.StockCheckAttempt.stream_id == w.stream,
            db.StockCheckAttempt.stream_sequence > 351)
        if blocked == 'unconsented':
            c.execute(update(Authorization).where(Authorization.job_id.in_(newer)).values(consented_at=None))
        else:
            c.execute(update(Job).where(Job.id.in_(newer)).values(source_origin='OFFLINE_FIXTURE'))
    with private_client(w) as client:
        client.cookies.set(SESSION_COOKIE, w.watch.tokens[0])
        response = client.get(history_url(w))
        assert response.status_code == 200, response.text
        page = response.json()
        assert page['snapshot_sequence'] == page['latest_point']['sequence'] == 351
        assert page['extrema']['observation_count'] == 351
        assert page['previous_cursor'] is None
        assert [point['sequence'] for point in page['items']] == list(range(252, 352))


@pytest.mark.parametrize('blocked', ['origin', 'detached', 'foreign'])
def test_decision_eligibility_filters_precede_page_and_reverse_probe_limits(native, blocked):
    w = native
    populate(w, 501)
    values = {'origin': 'OFFLINE_FIXTURE'} if blocked == 'origin' else {'subscription_id': None}
    if blocked == 'foreign':
        values['recipient_id'] = w.watch.users[1]
    with w.databases.migration.begin() as c:
        c.execute(update(Decision).where(Decision.stream_id == w.stream,
            Decision.triggering_sequence > 351).values(**values))
    with private_client(w) as client:
        client.cookies.set(SESSION_COOKIE, w.watch.tokens[0])
        response = client.get(decision_url(w))
        assert response.status_code == 200, response.text
        page = response.json()
        assert page['snapshot_sequence'] == 501
        assert page['previous_cursor'] is None
        assert [item['triggering_sequence'] for item in page['items']] == list(range(252, 352))
        second = client.get(decision_url(w), params={'cursor': page['next_cursor']})
        assert second.status_code == 200, second.text
        back = client.get(decision_url(w), params={'cursor': second.json()['previous_cursor']})
        assert back.status_code == 200 and back.json()['items'] == page['items']
