"""Guarded local HTTPS cookie/CSRF preference mutations on synthetic streams."""
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import secrets
import socket
import time
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, event, func, select, text, update
from sqlalchemy.orm import Session

from backend.app.auth.config import AuthSettings
from backend.app.auth.models import AuthSession
from backend.app.auth.security import token_digest
from backend.app.browser.config import BrowserSettings
from backend.app.browser.security import SESSION_COOKIE, sign_csrf
from backend.app.database import models as db
from backend.app.events.tracking_models import TrackingAlertPreference as Preference
from backend.app.main import create_app
from backend.tests.integration.test_price_history_postgresql import saved
from backend.tests.integration.test_real_check_jobs_postgresql import work
from backend.tests.integration.test_recurring_checks_postgresql import recurring, execute, response
from backend.tests.integration.test_provider_quotas_postgresql import quota
from backend.tests.integration.test_tracking_alerts_postgresql import alerts

pytestmark = pytest.mark.db_integration
ORIGIN = 'https://localhost:5173'


@pytest.fixture(autouse=True)
def local_only(monkeypatch):
    original = socket.socket.connect
    def connect(sock, address):
        if not isinstance(address, tuple) or address[0] not in {'127.0.0.1', '::1', 'localhost'}:
            pytest.fail('Preference test attempted an external socket')
        return original(sock, address)
    monkeypatch.setattr(socket.socket, 'connect', connect)


def path(target):
    return f'/api/watchlist/{target.subscription}/streams/{target.stream}/alert-preferences'


def body(amount='100.25', restock=True):
    return {'target_price': {'amount': amount, 'currency': 'INR'} if amount is not None else None,
            'restock_enabled': restock}


def connect(alerts, target, *, enabled=True, scheme='https', peer='127.0.0.1'):
    settings = BrowserSettings(ORIGIN, secrets.token_bytes(64))
    app = create_app(database_settings=alerts.w.databases.app_target.settings,
        auth_settings=AuthSettings(120), browser_settings=settings, tracking_preview=enabled)
    client = TestClient(app, base_url=scheme + '://localhost:5173', client=(peer, 50000))
    client.cookies.set(SESSION_COOKIE, target.token)
    headers = {'Origin': ORIGIN, 'X-CSRF-Token': sign_csrf(settings.csrf_key, 'session', token_digest(target.token))}
    return client, headers


def put(client, target, headers, data=None, **kwargs):
    return client.put(path(target), json=body() if data is None else data, headers=headers, **kwargs)


def test_setting_update_disable_and_same_value_retry_keep_safe_baselines(alerts):
    target = alerts.create(enabled=False)
    with connect(alerts, target)[0] as c:
        # Exercise actual CSRF bootstrap rather than relying only on signed fixture tokens.
        csrf = c.get('/api/browser/auth/csrf', headers={'X-Stocktracker-CSRF': 'bootstrap', 'Origin': ORIGIN})
        assert csrf.status_code == 200
        headers = {'Origin': ORIGIN, 'X-CSRF-Token': csrf.json()['csrf_token']}
        first = put(c, target, headers)
        assert first.status_code == 200, first.text
        value = first.json()
        assert value['target_price'] == {'amount': '100.25', 'currency': 'INR'}
        assert value['baseline_sequence'] == 0 and value['restock_enabled'] is True
        assert value['preview_only'] and not value['live_verified'] and not value['delivery_allowed']
        assert value['origin'] == 'OFFLINE_FIXTURE'
        assert first.headers['cache-control'] == 'no-store'
        alerts.run(target, '120')
        assert put(c, target, headers).json() == value
        changed = put(c, target, headers, body('110')).json()
        assert changed['revision'] != value['revision'] and changed['baseline_sequence'] == 1
        disabled = put(c, target, headers, body(None, False)).json()
        assert disabled['target_price'] is None and disabled['restock_enabled'] is False
        assert put(c, target, headers, body(None, False)).json() == disabled
        alerts.run(target, '90')
        assert not any(d.kind == 'TARGET_PRICE' for d in alerts.decisions(target))
        read = c.get(path(target), params={'origin': 'OFFLINE_FIXTURE'})
        assert read.status_code == 200 and read.json()['restock_enabled'] is False
        assert all(secret not in first.text for secret in [target.token, 'token_digest', 'source_product_name'])


@pytest.mark.parametrize('attack', ['missing_csrf', 'wrong_csrf', 'cross_origin', 'foreign_referer', 'host',
                                   'duplicate_origin', 'cross_site', 'wrong_type', 'bearer', 'no_session',
                                   'expired_csrf', 'foreign_csrf', 'absent_source'])
def test_mutations_require_cookie_csrf_and_trusted_source_before_writes(alerts, attack):
    target = alerts.create(enabled=False)
    c, headers = connect(alerts, target)
    headers['Content-Type'] = 'application/json'
    if attack == 'missing_csrf': headers.pop('X-CSRF-Token')
    elif attack == 'wrong_csrf': headers['X-CSRF-Token'] = 'invalid'
    elif attack == 'expired_csrf':
        settings = c.app.state.browser_settings
        headers['X-CSRF-Token'] = sign_csrf(settings.csrf_key, 'session', token_digest(target.token), now=int(time.time()) - 601)
    elif attack == 'foreign_csrf':
        headers['X-CSRF-Token'] = sign_csrf(c.app.state.browser_settings.csrf_key, 'session', token_digest('synthetic-other-token'))
    elif attack == 'absent_source': headers.pop('Origin')
    elif attack == 'cross_origin': headers['Origin'] = 'https://evil.invalid'
    elif attack == 'foreign_referer': headers['Referer'] = 'https://evil.invalid/'
    elif attack == 'host': headers['Host'] = 'evil.invalid'
    elif attack == 'cross_site': headers['Sec-Fetch-Site'] = 'cross-site'
    elif attack == 'wrong_type': headers['Content-Type'] = 'text/plain'
    elif attack in {'bearer', 'no_session'}:
        c.cookies.clear()
        if attack == 'bearer': headers['Authorization'] = 'Bearer ' + target.token
    elif attack == 'duplicate_origin': headers = list(headers.items()) + [('Origin', ORIGIN)]
    with c:
        result = put(c, target, headers)
        assert result.status_code in {401, 403}
    with Session(alerts.w.databases.application) as session:
        assert session.get(Preference, (target.subscription, target.stream)) is None


@pytest.mark.parametrize('gate', ['disabled', 'http', 'remote', 'query'])
def test_no_request_toggle_or_insecure_preview_can_mutate(alerts, gate):
    target = alerts.create(enabled=False)
    c, headers = connect(alerts, target, enabled=gate != 'disabled',
        scheme='http' if gate == 'http' else 'https', peer='203.0.113.1' if gate == 'remote' else '127.0.0.1')
    with c:
        result = put(c, target, headers, params={'origin': 'LIVE'} if gate == 'query' else {})
        assert result.status_code == (422 if gate == 'query' else 403 if gate == 'http' else 404)
    with Session(alerts.w.databases.application) as session:
        assert session.get(Preference, (target.subscription, target.stream)) is None


@pytest.mark.parametrize('invalid', ['money', 'extra', 'duplicate', 'oversized', 'chunked', 'malformed', 'missing'])
def test_invalid_payloads_are_bounded_sanitized_and_atomic(alerts, invalid):
    target = alerts.create(); initial = alerts.configure(target)
    c, headers = connect(alerts, target)
    raw = {'money': b'{"target_price":{"amount":1.234,"currency":"INR"},"restock_enabled":true}',
           'extra': b'{"target_price":null,"restock_enabled":true,"private":"sensitive-marker"}',
           'duplicate': b'{"target_price":null,"restock_enabled":true,"restock_enabled":false}',
           'oversized': b' ' * 1025, 'chunked': b' ' * 1025,
           'malformed': b'{sensitive-marker', 'missing': b'{}'}[invalid]
    headers['Content-Type'] = 'application/json'
    with c:
        result = c.put(path(target), content=(iter([raw[:500], raw[500:]]) if invalid == 'chunked' else raw), headers=headers)
        assert result.status_code == (413 if invalid in {'oversized', 'chunked'} else 422)
        assert 'sensitive-marker' not in result.text
    assert alerts.configure(target) == initial


@pytest.mark.parametrize('admin', [False, True])
def test_owner_random_and_cross_product_streams_are_indistinguishable(alerts, admin):
    owner, other = alerts.create(), alerts.create()
    if admin: alerts.w.mutate(update(db.User).where(db.User.id == other.user).values(role=db.AccountRole.ADMIN))
    c, headers = connect(alerts, other)
    with c:
        for subscription, stream in [(owner.subscription, owner.stream), (uuid4(), uuid4()), (other.subscription, owner.stream)]:
            result = c.put(f'/api/watchlist/{subscription}/streams/{stream}/alert-preferences', json=body(), headers=headers)
            assert result.status_code == 404 and result.json() == {'detail': 'Watchlist entry not found.'}


@pytest.mark.parametrize('change', ['revoked', 'expired', 'disabled', 'unsubscribed'])
def test_invalidated_authorization_cannot_mutate(alerts, change):
    target = alerts.create()
    if change == 'revoked': alerts.w.mutate(update(AuthSession).where(AuthSession.user_id == target.user).values(revoked_at=func.clock_timestamp()))
    elif change == 'expired':
        with alerts.w.databases.migration.begin() as connection:
            connection.execute(update(AuthSession).where(AuthSession.user_id == target.user).values(
                created_at=func.now() - text("interval '2 hours'"), expires_at=func.now() - text("interval '1 hour'")))
    elif change == 'disabled': alerts.w.mutate(update(db.User).where(db.User.id == target.user).values(status=db.AccountStatus.DISABLED))
    else:
        from backend.app.watchlist.service import WatchlistService
        WatchlistService(alerts.saved.reader.auth, lambda: None).remove(target.token, target.subscription)
    c, headers = connect(alerts, target)
    with c: assert put(c, target, headers).status_code == (404 if change == 'unsubscribed' else 401)


def test_context_and_owner_settings_stay_separate(alerts):
    first = alerts.create(); second = alerts.create(product=first.product)
    separate = alerts.create(product=first.product, baseline='synthetic-new-baseline')
    for target, amount in [(first, '100.123456'), (second, '80'), (separate, '60')]:
        c, headers = connect(alerts, target)
        with c: assert put(c, target, headers, body(amount)).status_code == 200
    with Session(alerts.w.databases.application) as session:
        assert [session.get(Preference, (t.subscription, t.stream)).target_price_inr for t in [first, second, separate]] == [Decimal('100.123456'), Decimal('80'), Decimal('60')]


def test_concurrent_identical_puts_have_one_revision_and_no_baseline_reset(alerts):
    target = alerts.create(enabled=False)
    def write(_):
        c, headers = connect(alerts, target)
        with c: return put(c, target, headers).json()
    with ThreadPoolExecutor(max_workers=3) as pool: values = list(pool.map(write, range(3)))
    assert len({v['revision'] for v in values}) == 1
    assert {v['baseline_sequence'] for v in values} == {0}


def test_api_update_during_claim_invalidates_old_snapshot_without_retroactive_alert(alerts):
    target = alerts.create(); alerts.run(target, '120'); claim = alerts.claim(target)
    c, headers = connect(alerts, target)
    with c: result = put(c, target, headers, body('110'))
    assert result.status_code == 200 and result.json()['baseline_sequence'] == 1
    assert execute(alerts.w, claim, alerts.raw(target, '90')).status == 'PERSISTED'
    assert len(alerts.decisions(target)) == 1
    alerts.run(target, '90')
    assert alerts.decisions(target)[-1].kind != 'TARGET_PRICE'
    with Session(alerts.w.databases.application) as session:
        assert session.scalar(select(func.count()).select_from(db.NotificationOutbox)) == 0
        assert session.scalar(select(func.count()).select_from(db.StockEvent)) == 0


def test_failed_preference_transaction_rolls_back_without_changing_decisions(alerts):
    target = alerts.create(); initial = alerts.configure(target)
    c, headers = connect(alerts, target)
    def fail(session, context):
        if any(isinstance(row, Preference) for row in session.dirty): raise ValueError('private-failure-marker')
    event.listen(Session, 'after_flush', fail)
    try:
        with c:
            result = put(c, target, headers, body('95'))
            assert result.status_code == 503 and 'private-failure-marker' not in result.text
    finally: event.remove(Session, 'after_flush', fail)
    assert alerts.configure(target) == initial and alerts.decisions(target) == []


@pytest.mark.parametrize('change', ['target', 'disable', 'change_revert'])
def test_api_preference_changes_make_inflight_claims_ineligible(alerts, change):
    target = alerts.create(); claim = alerts.claim(target)
    c, headers = connect(alerts, target)
    with c:
        assert put(c, target, headers, body('80' if change != 'disable' else None, change != 'disable')).status_code == 200
        if change == 'change_revert': assert put(c, target, headers, body('100')).status_code == 200
    assert execute(alerts.w, claim, alerts.raw(target, '90')).status == 'PERSISTED'
    assert alerts.decisions(target) == []


def test_validated_pin_context_preferences_remain_separate(alerts):
    first = alerts.create(provider='clair', pin='700001', enabled=False)
    other = alerts.create(provider='clair', pin='110001', enabled=False)
    c, headers = connect(alerts, first)
    with c:
        assert put(c, first, headers, body('40')).status_code == 200
        result = c.put(f'/api/watchlist/{first.subscription}/streams/{other.stream}/alert-preferences', json=body('60'), headers=headers)
        assert result.status_code == 404
    with Session(alerts.w.databases.application) as session:
        assert session.get(Preference, (first.subscription, first.stream)).target_price_inr == 40
        assert session.get(Preference, (other.subscription, other.stream)) is None


def test_failure_of_final_session_revalidation_rolls_back_preference(alerts, monkeypatch):
    from backend.app.auth.service import AuthService, unauthorized
    target = alerts.create(); initial = alerts.configure(target)
    original = AuthService.authenticate_in_session
    calls = 0
    def revalidate(self, session, token, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 2: raise unauthorized()
        return original(self, session, token, **kwargs)
    c, headers = connect(alerts, target)
    with monkeypatch.context() as patch:
        patch.setattr(AuthService, 'authenticate_in_session', revalidate)
        with c: assert put(c, target, headers, body('95')).status_code == 401
    assert calls == 2 and alerts.configure(target) == initial


def test_concurrent_different_values_remain_serial_complete_replacements(alerts):
    target = alerts.create(enabled=False)
    def write(value):
        c, headers = connect(alerts, target)
        with c:
            result = put(c, target, headers, body(value, value == '80'))
            assert result.status_code == 200
            return result.json()
    with ThreadPoolExecutor(max_workers=2) as pool: receipts = list(pool.map(write, ['80', '90']))
    assert len({v['revision'] for v in receipts}) == 2
    with Session(alerts.w.databases.application) as session:
        row = session.get(Preference, (target.subscription, target.stream))
        assert (row.target_price_inr, row.restock_enabled) in {(Decimal('80'), True), (Decimal('90'), False)}
        assert row.revision in {UUID(v['revision']) for v in receipts}


def test_same_owner_context_switch_does_not_overwrite_previous_context(alerts):
    from types import SimpleNamespace
    first = alerts.create()
    separate = alerts.create(product=first.product, baseline='synthetic-context-switch')
    switched = SimpleNamespace(subscription=first.subscription, stream=separate.stream)
    initial = alerts.configure(first)
    c, headers = connect(alerts, first)
    with c:
        result = put(c, switched, headers, body('75', False))
        assert result.status_code == 200
    with Session(alerts.w.databases.application) as session:
        assert session.get(Preference, (first.subscription, first.stream)).revision == initial.revision
        assert session.get(Preference, (first.subscription, separate.stream)).target_price_inr == 75
        assert session.get(Preference, (separate.subscription, separate.stream)).target_price_inr == 100


def test_identical_api_retry_during_outstanding_check_keeps_valid_snapshot(alerts):
    target = alerts.create(); alerts.run(target, '120'); claim = alerts.claim(target)
    original = alerts.configure(target)
    c, headers = connect(alerts, target)
    with c:
        result = put(c, target, headers, body('100'))
        assert result.status_code == 200 and UUID(result.json()['revision']) == original.revision
    assert execute(alerts.w, claim, alerts.raw(target, '90')).status == 'PERSISTED'
    assert alerts.decisions(target)[-1].kind == 'TARGET_PRICE'
