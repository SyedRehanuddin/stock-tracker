"""Owner-scoped HTTPS local preview; guarded PostgreSQL and synthetic evidence."""
from uuid import uuid4
from datetime import timedelta
from decimal import Decimal
import secrets
import socket

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, event, func, select, text, update

from backend.app.auth.models import AuthSession
from backend.app.auth.config import AuthSettings
from backend.app.auth.service import AuthFailure
from backend.app.browser.config import BrowserSettings
from backend.app.browser.security import SESSION_COOKIE
from backend.app.database import models as db
from backend.app.main import create_app
from backend.app.observations.price_history import EvidenceOrigin
from backend.app.providers import CustomerRating, ProductImage, ProductMetadata, Price, ReferencePrice, ReferencePriceKind
from sqlalchemy.orm import Session
from backend.tests.integration.test_price_history_postgresql import saved
from backend.tests.integration.test_real_check_jobs_postgresql import work
from backend.tests.integration.test_recurring_checks_postgresql import recurring, execute, response
from backend.tests.integration.test_provider_quotas_postgresql import quota
from backend.tests.integration.test_tracking_alerts_postgresql import alerts

pytestmark = pytest.mark.db_integration


@pytest.fixture(autouse=True)
def local_database_only(monkeypatch):
    original = socket.socket.connect
    def connect(sock, address):
        if not isinstance(address, tuple) or address[0] not in {'127.0.0.1', '::1', 'localhost'}:
            pytest.fail('Tracking reads attempted an external socket')
        return original(sock, address)
    monkeypatch.setattr(socket.socket, 'connect', connect)


def client(saved, *, enabled=True, base_url='https://localhost:5173', peer='127.0.0.1'):
    return TestClient(create_app(database_settings=saved.w.databases.app_target.settings,
        auth_settings=AuthSettings(120), browser_settings=BrowserSettings('https://localhost:5173', secrets.token_bytes(64)),
        tracking_preview=enabled), base_url=base_url, client=(peer, 50000))


def path(target, suffix='summary'):
    return f'/api/watchlist/{target.subscription}/streams/{target.stream}/{suffix}'


def get(c, target, suffix='summary', **params):
    return c.get(path(target, suffix), params={'origin': 'UNVERIFIED', **params},
        headers={'Authorization': 'Bearer ' + target.token})


def test_preview_is_disabled_by_default_without_publishing_metadata(saved):
    target = saved.create(); saved.append(target)
    with client(saved, enabled=False) as c:
        assert get(c, target).status_code == 404


def test_owner_summary_history_gaps_and_tracked_extrema(saved):
    target = saved.create()
    saved.append(target, '120'); saved.append(target, None, db.Availability.UNKNOWN); saved.append(target, '90')
    with client(saved) as c:
        response = get(c, target)
        assert response.status_code == 200, response.text
        body = response.json()
        assert body['latest']['sequence'] == 3 and body['latest']['current_price']['amount'] == '90'
        assert body['extrema']['lowest']['amount'] == '90' and body['extrema']['highest']['amount'] == '120'
        assert body['preview_only'] is True and body['live_verified'] is False
        page = get(c, target, 'price-history', limit=2).json()
        assert [p['sequence'] for p in page['items']] == [1, 2]
        assert page['items'][1]['price'] is None and page['items'][1]['gap_reason'] == 'UNKNOWN'
        page2 = get(c, target, 'price-history', after_sequence=page['next_sequence'], through_sequence=page['snapshot_sequence']).json()
        assert [p['sequence'] for p in page2['items']] == [3]
        assert response.headers['cache-control'] == 'no-store'
        assert not any(key in response.text for key in ['error_details', 'token_digest', 'seller_id', 'source_product_name'])


@pytest.mark.parametrize('admin', [False, True])
@pytest.mark.parametrize('suffix', ['summary', 'price-history', 'alert-preferences', 'alert-decisions'])
def test_cross_owner_random_identifiers_and_admin_have_same_404(saved, admin, suffix):
    owner, other = saved.create(), saved.create()
    if admin: saved.w.mutate(update(db.User).where(db.User.id == other.user).values(role=db.AccountRole.ADMIN))
    with client(saved) as c:
        for subscription, stream in [(owner.subscription, owner.stream), (uuid4(), owner.stream), (other.subscription, owner.stream)]:
            response = c.get(f'/api/watchlist/{subscription}/streams/{stream}/{suffix}', params={'origin': 'UNVERIFIED'},
                headers={'Authorization': 'Bearer ' + other.token})
            assert response.status_code == 404 and response.json() == {'detail': 'Watchlist entry not found.'}


def test_cookie_boundary_and_cross_origin_rejection(saved):
    target = saved.create(); saved.append(target)
    with client(saved) as c:
        c.cookies.set(SESSION_COOKIE, target.token)
        response = c.get(path(target), params={'origin': 'UNVERIFIED'})
        assert response.status_code == 200
        assert c.get(path(target), params={'origin': 'UNVERIFIED'}, headers={'Origin': 'https://evil.invalid'}).status_code == 403
        assert c.patch(path(target), json={}).status_code == 403


def test_bounded_snapshot_rejects_before_full_history_scan(saved):
    from backend.app.observations.price_reader import PriceHistoryReader
    target = saved.create()
    for i in range(4): saved.append(target, str(i))
    with pytest.raises(AuthFailure) as caught:
        PriceHistoryReader(saved.reader.auth).history(target.token, target.subscription, target.stream,
            origin=EvidenceOrigin.UNVERIFIED, max_snapshot_rows=3)
    assert caught.value.status == 413


@pytest.mark.parametrize('suffix', ['summary', 'price-history', 'alert-preferences', 'alert-decisions'])
def test_unauthenticated_and_revoked_reads_fail_closed(saved, suffix):
    target = saved.create()
    with client(saved) as c:
        assert c.get(path(target, suffix), params={'origin': 'UNVERIFIED'}).status_code == 401
        saved.w.mutate(update(AuthSession).where(AuthSession.user_id == target.user).values(revoked_at=func.clock_timestamp()))
        assert get(c, target, suffix).status_code == 401


@pytest.mark.parametrize('change', ['expired', 'disabled'])
def test_expired_and_disabled_accounts_cannot_read(saved, change):
    target = saved.create()
    if change == 'expired':
        with saved.w.databases.migration.begin() as connection:
            connection.execute(update(AuthSession).where(AuthSession.user_id == target.user).values(
                created_at=func.now() - text("interval '2 hours'"), expires_at=func.now() - text("interval '1 hour'")))
    else:
        saved.w.mutate(update(db.User).where(db.User.id == target.user).values(status=db.AccountStatus.DISABLED))
    with client(saved) as c: assert get(c, target).status_code == 401


@pytest.mark.parametrize('mutation', ['revoke', 'unsubscribe', 'disable'])
@pytest.mark.parametrize('suffix', ['summary', 'price-history', 'alert-preferences', 'alert-decisions', 'streams'])
def test_auth_is_revalidated_after_the_history_query(saved, mutation, suffix):
    target = saved.create(); saved.append(target)
    fired = False
    def intervene(conn, cursor, statement, params, context, many):
        nonlocal fired
        relevant = ('stocktracker.tracking_alert_preferences' if suffix == 'alert-preferences' else
            'FROM stocktracker.observation_streams' if suffix == 'streams' else
            'LEFT OUTER JOIN stocktracker.real_check_jobs')
        if fired or relevant not in statement: return
        fired = True
        if mutation == 'revoke':
            saved.w.mutate(update(AuthSession).where(AuthSession.user_id == target.user).values(revoked_at=func.clock_timestamp()))
        elif mutation == 'disable':
            saved.w.mutate(update(db.User).where(db.User.id == target.user).values(status=db.AccountStatus.DISABLED))
        else:
            saved.w.mutate(delete(db.UserSubscription).where(db.UserSubscription.id == target.subscription))
    engine = saved.w.databases.application
    event.listen(engine, 'after_cursor_execute', intervene)
    from backend.app.auth.dependencies import get_runtime
    app_client = client(saved)
    app_client.app.dependency_overrides[get_runtime] = lambda: saved.reader.auth
    try:
        with app_client as c:
            result = (c.get(f'/api/watchlist/{target.subscription}/streams', params={'origin': 'UNVERIFIED'},
                headers={'Authorization': 'Bearer ' + target.token}) if suffix == 'streams' else get(c, target, suffix))
        assert fired and result.status_code == (404 if mutation == 'unsubscribe' else 401)
    finally: event.remove(engine, 'after_cursor_execute', intervene)


def test_empty_stream_has_no_fictional_observations_or_preferences(saved):
    target = saved.create()
    with client(saved) as c:
        body = get(c, target).json()
        assert 'latest' not in body and body['extrema']['price_count'] == 0
        assert get(c, target, 'price-history').json()['items'] == []
        prefs = get(c, target, 'alert-preferences').json()
        assert prefs['configured'] is False and prefs['target_price'] is None
        assert get(c, target, 'alert-decisions').json()['items'] == []


def test_metadata_is_validated_and_never_invented(saved):
    target = saved.create()
    saved.append(target, '80', metadata=ProductMetadata(
        image=ProductImage('https://m.media-amazon.com/images/I/synthetic.jpg'),
        reference_price=ReferencePrice(Price(Decimal('100'), 'INR', False), ReferencePriceKind.MRP),
        rating=CustomerRating(Decimal('4.2'), 10)))
    with client(saved) as c:
        body = get(c, target).json()['latest']
        assert body['discount_percentage'] == '20.00' and body['ratings_count'] == 10
        assert body['image_url'].endswith('/synthetic.jpg')
        saved.append(target, '90')
        body = get(c, target).json()['latest']
        assert 'image_url' not in body and 'reference_price' not in body and 'rating' not in body


def test_invalid_saved_receipt_remains_an_explicit_gap(saved):
    from backend.tests.integration.test_tracking_postgresql import NOW
    target = saved.create(); saved.append(target, '1', observed_at=NOW - timedelta(seconds=1))
    with client(saved) as c:
        body = get(c, target).json()
        assert body['latest']['availability'] == 'UNKNOWN' and body['latest']['gap_reason'] == 'INVALID_EVIDENCE'
        assert 'current_price' not in body['latest'] and body['extrema']['price_count'] == 0


@pytest.mark.parametrize('mode', ['provider', 'baseline', 'pin'])
def test_contexts_never_merge_prices_or_location_evidence(saved, mode):
    first = saved.create(); saved.append(first, '120')
    kwargs = {'product': first.product, 'provider': 'synthetic-other'} if mode == 'provider' else (
        {'product': first.product, 'baseline': 'other-baseline'} if mode == 'baseline' else {'provider': 'clair', 'pin': '700001'})
    second = saved.create(**kwargs); saved.append(second, '1')
    with client(saved) as c:
        assert get(c, first).json()['extrema']['lowest']['amount'] == '120'
        body = get(c, second).json()
        assert body['extrema']['lowest']['amount'] == '1'
        assert body['latest']['delivery_evidence_matches_pin'] == (mode == 'pin')
        assert body['scope']['pin'] == '700001' if mode == 'pin' else 'pin' not in body['scope']


def test_origin_cohorts_are_separate_and_explicit(saved, recurring, quota):
    target = saved.create(); saved.append(target, '1')
    recurring.jobs.admit(target.stream); claim = recurring.jobs.claim_execution()
    assert execute(recurring, claim, response(recurring, target.stream)).status == 'PERSISTED'
    with client(saved) as c:
        imported = get(c, target).json()
        offline = get(c, target, origin='OFFLINE_FIXTURE').json()
        assert imported['extrema']['lowest']['amount'] == '1' and imported['latest']['sequence'] == 1
        assert offline['extrema']['lowest']['amount'] == '4013' and offline['latest']['sequence'] == 2
        assert not imported['live_verified'] and not offline['live_verified']
        for origin in ['LIVE', 'live_verified', '']:
            assert get(c, target, origin=origin).status_code == 422
        assert c.get(path(target), headers={'Authorization': 'Bearer ' + target.token}).status_code == 422


def test_history_snapshot_is_stable_when_new_evidence_is_appended(saved):
    target = saved.create()
    for price in ['120', '90', '80']: saved.append(target, price)
    with client(saved) as c:
        first = get(c, target, 'price-history', limit=2).json()
        saved.append(target, '1')
        second = get(c, target, 'price-history', after_sequence=first['next_sequence'], through_sequence=first['snapshot_sequence']).json()
        assert [p['sequence'] for p in second['items']] == [3]
        assert second['extrema'] == first['extrema']


@pytest.mark.parametrize('params', [{'limit': 0}, {'limit': 101}, {'after_sequence': -1},
    {'after_sequence': 2, 'through_sequence': 1}, {'through_sequence': 999}, {'through_sequence': 9223372036854775808}])
def test_invalid_history_bounds_are_sanitized_422(saved, params):
    target = saved.create()
    with client(saved) as c:
        result = get(c, target, 'price-history', **params)
        assert result.status_code == 422 and 'input' not in result.json()


def test_stream_discovery_uses_context_bound_keyset_pages(saved):
    first = saved.create(baseline='a'); second = saved.create(product=first.product, baseline='b')
    other = saved.create()
    with client(saved) as c:
        url = f'/api/watchlist/{first.subscription}/streams'
        headers = {'Authorization': 'Bearer ' + first.token}
        one = c.get(url, params={'origin': 'UNVERIFIED', 'limit': 1}, headers=headers).json()
        two = c.get(url, params={'origin': 'UNVERIFIED', 'limit': 1, 'cursor': one['next_cursor']}, headers=headers).json()
        assert one['items'][0]['stream_id'] == str(first.stream) and two['items'][0]['stream_id'] == str(second.stream)
        assert two['next_cursor'] is None
        assert c.get(url, params={'origin': 'UNVERIFIED', 'cursor': 'malformed'}, headers=headers).status_code == 422
        assert c.get(f'/api/watchlist/{other.subscription}/streams', params={'origin': 'UNVERIFIED', 'cursor': one['next_cursor']},
            headers={'Authorization': 'Bearer ' + other.token}).status_code == 422


def test_real_api_work_guard_covers_all_cohorts_before_projection(saved):
    target = saved.create(); identifier = saved.append(target, '1')
    with Session(saved.w.databases.application) as session, session.begin():
        original = session.get(db.StockCheckAttempt, identifier)
        values = {column.name: getattr(original, column.name) for column in db.StockCheckAttempt.__table__.columns}
        for sequence in range(2, 502):
            session.add(db.StockCheckAttempt(**{**values, 'id': uuid4(), 'stream_sequence': sequence}))
    with client(saved) as c:
        assert get(c, target, 'price-history').status_code == 413
        assert get(c, target, 'price-history', origin='OFFLINE_FIXTURE').status_code == 413
        body = get(c, target, 'price-history', through_sequence=500).json()
        assert len(body['items']) == 50 and body['extrema']['observation_count'] == 500


def test_all_read_queries_are_readonly_timed_and_never_lock(saved):
    from backend.app.auth.dependencies import get_runtime
    target = saved.create(); saved.append(target)
    statements = []
    def inspect(conn, cursor, statement, params, context, many):
        statements.append(statement)
        if 'LEFT OUTER JOIN stocktracker.real_check_jobs' in statement:
            assert conn.scalar(text('SHOW transaction_read_only')) == 'on'
            assert conn.scalar(text('SHOW statement_timeout')) == '3s'
    engine = saved.w.databases.application
    event.listen(engine, 'before_cursor_execute', inspect)
    c = client(saved); c.app.dependency_overrides[get_runtime] = lambda: saved.reader.auth
    try:
        with c:
            for suffix in ['summary', 'price-history', 'alert-preferences', 'alert-decisions']:
                assert get(c, target, suffix).status_code == 200
    finally: event.remove(engine, 'before_cursor_execute', inspect)
    assert not any(s.lstrip().upper().startswith(('INSERT', 'UPDATE', 'DELETE')) or 'FOR UPDATE' in s for s in statements)


def test_owner_offline_preferences_and_decisions_are_not_notifications(alerts):
    first = alerts.create(amount='100'); second = alerts.create(product=first.product, amount='80')
    alerts.run(first, '120'); alerts.run(first, '90')
    with client(alerts.saved) as c:
        prefs = get(c, first, 'alert-preferences', origin='OFFLINE_FIXTURE').json()
        assert prefs['target_price']['amount'] == '100'
        one = get(c, first, 'alert-decisions', origin='OFFLINE_FIXTURE', limit=1).json()
        two = get(c, first, 'alert-decisions', origin='OFFLINE_FIXTURE', after_sequence=one['next_sequence'],
            through_sequence=one['snapshot_sequence']).json()
        assert [p['kind'] for p in one['items'] + two['items']] == ['NO_ALERT', 'TARGET_PRICE']
        assert all(p['delivery_allowed'] is False and p['origin'] == 'OFFLINE_FIXTURE' for p in two['items'])
        other = get(c, second, 'alert-decisions', origin='OFFLINE_FIXTURE').json()
        assert [p['kind'] for p in other['items']] == ['NO_ALERT', 'NO_ALERT']
        assert get(c, first, 'alert-decisions').json()['items'] == []
    with Session(alerts.w.databases.application) as session:
        assert session.scalar(select(func.count()).select_from(db.StockEvent)) == 0
        assert session.scalar(select(func.count()).select_from(db.NotificationOutbox)) == 0


def test_default_app_does_not_publish_preview_routes_or_schema():
    with TestClient(create_app()) as c:
        assert not any('/streams' in path for path in c.get('/openapi.json').json()['paths'])
        assert c.get(f'/api/watchlist/{uuid4()}/streams', params={'origin': 'UNVERIFIED'}).status_code == 404


def test_decisions_check_triggering_observation_provenance_not_only_the_label(alerts):
    from backend.app.events.tracking_models import TrackingAlertDecision
    target = alerts.create(); alerts.run(target, '120'); alerts.run(target, '90')
    old = alerts.decisions(target)[-1]
    with Session(alerts.w.databases.application) as session, session.begin():
        original = session.get(db.StockCheckAttempt, old.triggering_observation_id)
        values = {column.name: getattr(original, column.name) for column in db.StockCheckAttempt.__table__.columns}
        unverified = db.StockCheckAttempt(**{**values, 'id': uuid4(), 'real_job_id': None, 'stream_sequence': 3})
        session.add(unverified); session.flush(); unverified_id = unverified.id
    # Simulate structurally legal trusted-server corruption; API must not label
    # an unverified triggering row as an offline execution decision.
    with alerts.w.databases.migration.begin() as connection:
        connection.execute(update(TrackingAlertDecision).where(TrackingAlertDecision.id == old.id).values(
            triggering_observation_id=unverified_id, triggering_sequence=3,
            previous_observation_id=old.triggering_observation_id, previous_sequence=2))
    with client(alerts.saved) as c:
        body = get(c, target, 'alert-decisions', origin='OFFLINE_FIXTURE').json()
        assert [item['kind'] for item in body['items']] == ['NO_ALERT']


@pytest.mark.parametrize('scenario', ['prices', 'restock'])
def test_api_preserves_all_four_offline_decision_kinds(alerts, scenario):
    target = alerts.create()
    if scenario == 'prices':
        alerts.run(target, '90'); alerts.run(target, '120'); alerts.run(target, '90')
        expected = ['ALREADY_MET', 'NO_ALERT', 'TARGET_PRICE']
    else:
        alerts.run(target, None, 'UNAVAILABLE'); alerts.run(target, '90')
        expected = ['NO_ALERT', 'RESTOCK']
    with client(alerts.saved) as c:
        body = get(c, target, 'alert-decisions', origin='OFFLINE_FIXTURE').json()
        assert [item['kind'] for item in body['items']] == expected
        assert body['live_verified'] is False and all(item['delivery_allowed'] is False for item in body['items'])


@pytest.mark.parametrize('suffix', ['summary', 'price-history', 'alert-preferences', 'alert-decisions'])
def test_database_failures_are_sanitized_and_not_cached(saved, monkeypatch, suffix):
    from backend.app.auth.service import AuthService
    target = saved.create()
    def unavailable(*args, **kwargs):
        raise RuntimeError('Synthetic private connection detail: must never escape')
    monkeypatch.setattr(AuthService, 'authenticate_in_session', unavailable)
    with client(saved) as c:
        result = get(c, target, suffix)
        assert result.status_code == 503 and result.json() == {'detail': 'Authentication service unavailable.'}
        assert 'private connection' not in result.text and result.headers['cache-control'] == 'no-store'


def test_no_request_or_environment_value_can_enable_default_preview(monkeypatch):
    monkeypatch.setenv('TRACKING_PREVIEW', 'true')
    with TestClient(create_app(), base_url='https://localhost:5173', client=('127.0.0.1', 50000)) as c:
        result = c.get(f'/api/watchlist/{uuid4()}/streams?origin=UNVERIFIED&tracking_preview=true',
            headers={'X-Tracking-Preview': 'true'})
        assert result.status_code == 404
