"""Private native alert API composition; synthetic evidence on guarded test DB only."""
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from uuid import uuid4
import pytest
from sqlalchemy import delete, func, select

from backend.app.browser.security import SESSION_COOKIE
from backend.app.database import models as db
from backend.app.events.tracking_models import TrackingAlertDecision as Decision, TrackingAlertPreference as Preference
from backend.app.events.tracking_preferences import TrackingAlertPreferences
from backend.app.main import create_app
from backend.app.providers import Price
from backend.app.real_checks.asa_routes import ASAEntry
from backend.app.watchlist.service import WatchlistService
from backend.app.watchlist.config import WatchlistSettings
from backend.tests.integration.test_saved_watchlist_history_postgresql import (
    private_client, native, shot, amazon, watch, quota, usd_wire, local_database_only,
)

pytestmark = pytest.mark.db_integration


def path(w, suffix='alert-preferences', subscription=None, stream=None):
    return f'/api/watchlist/{subscription or w.sub}/clair-private/streams/{stream or w.stream}/{suffix}'


def put(client, url, body):
    proof = client.get('/api/browser/auth/csrf', headers={'X-StockTracker-CSRF': 'bootstrap', 'Origin': 'https://localhost:8445'})
    assert proof.status_code == 200
    return client.put(url, json=body, headers={'Origin': 'https://localhost:8445', 'X-CSRF-Token': proof.json()['csrf_token']})


def test_native_settings_update_disable_and_retained_revision(native):
    w = native
    with private_client(w) as client:
        client.cookies.set(SESSION_COOKIE, w.watch.tokens[0])
        initial = client.get(path(w)); assert initial.status_code == 200
        assert initial.json()['source_origin'] == 'NATIVE_HTTPS'
        body = {'target_price': {'amount': '4299.000001', 'currency': 'INR'}, 'restock_enabled': True}
        saved = put(client, path(w), body); assert saved.status_code == 200
        assert saved.json()['target_price']['amount'] == '4299.000001'
        assert put(client, path(w), body).json()['revision'] == saved.json()['revision']
        cleared = put(client, path(w), {'target_price': None, 'restock_enabled': False})
        assert cleared.status_code == 200 and cleared.json()['revision'] != saved.json()['revision']
        assert client.get(path(w)).json()['target_price'] is None
        assert put(client, path(w), {'target_price': None, 'restock_enabled': False}).json()['revision'] == cleared.json()['revision']
    with w.databases.application.connect() as c:
        assert c.scalar(select(func.count()).select_from(Preference)) == 1
        assert c.scalar(select(func.count()).select_from(db.NotificationOutbox)) == 0
        assert c.scalar(select(db.UserSubscription.status).where(db.UserSubscription.id == w.sub)) == 'PAUSED'


def test_one_saved_receipt_is_not_replayed_when_alerts_are_created(native):
    w = native
    with w.databases.migration.begin() as c: c.execute(delete(Preference))
    w.run_native_fixture(4299)
    with private_client(w) as client:
        client.cookies.set(SESSION_COOKIE, w.watch.tokens[0])
        assert client.get(path(w)).json()['configured'] is False
        saved = put(client, path(w), {'target_price': {'amount': '4300', 'currency': 'INR'}, 'restock_enabled': True})
        assert saved.status_code == 200 and saved.json()['baseline_sequence'] == 1
        history = client.get(path(w, 'alert-decisions')); assert history.status_code == 200
        assert history.json()['items'] == [] and history.json()['snapshot_sequence'] == 1
    with w.databases.application.connect() as c:
        assert c.scalar(select(func.count()).select_from(Decision)) == 0
        assert c.scalar(select(func.count()).select_from(db.NotificationOutbox)) == 0


@pytest.mark.parametrize('first,expected', [('AVAILABLE', 'TARGET_PRICE'), ('UNAVAILABLE', 'RESTOCK'), ('UNKNOWN', 'ALREADY_MET')])
def test_native_decisions_are_bounded_owner_scoped_and_not_sent(native, first, expected):
    w = native
    w.run_native_fixture(4400, state=first); w.run_native_fixture(4299)
    with private_client(w) as client:
        client.cookies.set(SESSION_COOKIE, w.watch.tokens[0])
        first_page = client.get(path(w, 'alert-decisions') + '?limit=1'); assert first_page.status_code == 200
        page = first_page.json(); assert len(page['items']) == 1 and page['next_sequence'] == 1
        second = client.get(path(w, 'alert-decisions') + f"?limit=1&after_sequence=1&through_sequence={page['snapshot_sequence']}").json()
        assert second['items'][0]['kind'] == expected
        assert second['items'][0]['origin'] == 'NATIVE_HTTPS' and second['items'][0]['delivery_allowed'] is False
        assert second['next_sequence'] is None
        earlier = client.get(path(w, 'alert-decisions') + '?through_sequence=1').json()
        assert earlier['snapshot_sequence'] == 1 and [d['triggering_sequence'] for d in earlier['items']] == [1]
        client.cookies.set(SESSION_COOKIE, w.watch.tokens[1])
        assert client.get(path(w, 'alert-decisions')).status_code == 404
        assert client.get(path(w)).status_code == 404
        assert put(client, path(w), {'target_price': None, 'restock_enabled': False}).status_code == 404
    with w.databases.application.connect() as c:
        assert c.scalar(select(func.count()).select_from(db.NotificationOutbox)) == 0


@pytest.mark.parametrize('amount', [4299, '1e3', '-1', '01', '4,299', '0.0000001', '1000000000000.000001', 'NaN'])
def test_native_price_input_is_exact_and_fail_closed(native, amount):
    w = native
    with private_client(w) as client:
        client.cookies.set(SESSION_COOKIE, w.watch.tokens[0])
        original = client.get(path(w)).json()
        assert put(client, path(w), {'target_price': {'amount': amount, 'currency': 'INR'}, 'restock_enabled': True}).status_code == 422
        assert client.get(path(w)).json() == original


def test_private_alert_guards_and_context_isolation(native):
    w = native
    general = WatchlistService(w.auth, WatchlistSettings).add_asa(w.watch.tokens[0], ASAEntry(input='B0GQTSHLLR', country='in'))
    with w.databases.application.connect() as c:
        general_stream = c.scalar(select(db.ObservationStream.id).where(db.ObservationStream.product_id == c.scalar(select(db.UserSubscription.product_id).where(db.UserSubscription.id == general.subscription_id))))
    with private_client(w) as client:
        assert client.get(path(w)).status_code == 401
        client.cookies.set(SESSION_COOKIE, w.watch.tokens[0])
        assert client.put(path(w), json={'target_price': None, 'restock_enabled': False}).status_code == 403
        assert client.get(path(w), headers={'Origin': 'https://evil.invalid'}).status_code == 403
        assert client.get(path(w, subscription=general.subscription_id, stream=general_stream)).status_code == 404
        assert client.get(path(w, stream=uuid4())).status_code == 404
        assert client.get(path(w) + '?origin=NATIVE_HTTPS').status_code == 422
        for query in ('limit=101', 'limit=1&limit=2', 'after_sequence=-1', 'origin=OFFLINE_FIXTURE'):
            assert client.get(path(w, 'alert-decisions') + '?' + query).status_code == 422
    default = create_app()
    assert not any('clair-private' in p for p in default.openapi()['paths'])


def test_native_concurrent_updates_remain_one_revision_for_identical_settings(native):
    w = native
    service = TrackingAlertPreferences(w.auth)
    def configure(_):
        return service.configure(w.watch.tokens[0], w.sub, w.stream, target=Price(Decimal('0.000001'), 'INR', False), restock_enabled=False)
    with ThreadPoolExecutor(max_workers=2) as pool: results = list(pool.map(configure, range(2)))
    assert results[0].revision == results[1].revision
    with private_client(w) as client:
        client.cookies.set(SESSION_COOKIE, w.watch.tokens[0])
        assert client.get(path(w)).json()['target_price']['amount'] == '0.000001'


def test_native_mutation_rejects_malformed_duplicate_and_oversized_bodies(native):
    w = native
    with private_client(w) as client:
        client.cookies.set(SESSION_COOKIE, w.watch.tokens[0])
        before = client.get(path(w)).json()
        bodies = [('{"target_price":null,"restock_enabled":false,"restock_enabled":true}', 422),
                  ('{"target_price":null,"restock_enabled":false,"owner":"other"}', 422),
                  ('{"target_price":{"amount":"1","currency":"USD"},"restock_enabled":false}', 422),
                  (' ' * 1025, 413)]
        for body, status in bodies:
            proof = client.get('/api/browser/auth/csrf', headers={'X-StockTracker-CSRF':'bootstrap', 'Origin':'https://localhost:8445'}).json()
            response = client.put(path(w), content=body, headers={'Content-Type':'application/json', 'Origin':'https://localhost:8445', 'X-CSRF-Token':proof['csrf_token']})
            assert response.status_code == status
        assert client.get(path(w)).json() == before


def test_native_decisions_keep_the_existing_history_work_limit(native, monkeypatch):
    from backend.app.auth.service import AuthFailure
    from backend.app.observations.price_reader import PriceHistoryReader
    seen = []
    def bounded(self, *args, **kwargs):
        seen.append(kwargs['max_snapshot_rows'])
        raise AuthFailure(413, 'Snapshot exceeds the private history work limit.')
    monkeypatch.setattr(PriceHistoryReader, 'history', bounded)
    with private_client(native) as client:
        client.cookies.set(SESSION_COOKIE, native.watch.tokens[0])
        response = client.get(path(native, 'alert-decisions'))
        assert response.status_code == 413 and seen == [500]
