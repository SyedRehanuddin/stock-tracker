"""Cookie-owner dashboard reads using existing PostgreSQL services; no new APIs."""
from datetime import timedelta
from uuid import UUID
import pytest
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session
from backend.tests.integration.test_browser_auth_postgresql import browser_db  # noqa: F401 -- shared isolated fixture
from backend.app.auth.models import AuthSession
from backend.app.database.models import AccountRole, User, UserSubscription, Product, StockCheckAttempt, StockEvent, NotificationOutbox
from backend.app.observations.execution import MockCheckExecutor
from backend.app.providers.models import ProductIdentity

pytestmark = pytest.mark.db_integration


@pytest.fixture
def dashboard_db(browser_db):
    b = browser_db
    try:
        yield b
    finally:
        with b.databases.application.begin() as connection:
            users = select(User.id).where(User.email.in_(b.emails))
            products = set(connection.scalars(select(UserSubscription.product_id).where(UserSubscription.user_id.in_(users)))) - b.initial_products
            for product in products:
                assert connection.scalar(select(UserSubscription.id).where(UserSubscription.product_id == product, UserSubscription.user_id.not_in(users)).limit(1)) is None
            connection.execute(delete(NotificationOutbox).where(NotificationOutbox.product_id.in_(products)))
            connection.execute(delete(StockEvent).where(StockEvent.product_id.in_(products)))
            connection.execute(delete(StockCheckAttempt).where(StockCheckAttempt.product_id.in_(products)))


def signup(b, who=0):
    assert b.signup(who).status_code == 201
    assert b.login(who).status_code == 200


def add(b, product='SIM-ORBIT-MOUSE', who=0):
    response = b.call('POST', '/api/watchlist', who, json={'product_id': product})
    assert response.status_code == 201
    return response.json()['subscription_id']


def test_fresh_cookie_account_has_a_real_empty_watchlist(dashboard_db):
    b = dashboard_db; signup(b)
    result = b.call('GET', '/api/watchlist')
    assert result.status_code == 200 and result.json() == {'items': [], 'capacity': 5}
    assert result.headers['cache-control'] == 'no-store'
    assert 'access_token' not in result.text and b.token() not in result.text


@pytest.mark.parametrize('role', [AccountRole.MEMBER, AccountRole.ADMIN])
def test_owner_and_admin_dashboard_reads_cannot_access_foreign_subscriptions(dashboard_db, role):
    b = dashboard_db; signup(b); signup(b, 1)
    with b.databases.application.begin() as connection:
        connection.execute(update(User).where(User.id == b.users[0]).values(role=role))
    own = add(b)
    foreign = add(b, 'SIM-NEBULA-KEYBOARD', 1)
    assert [item['subscription_id'] for item in b.call('GET', '/api/watchlist').json()['items']] == [own]
    assert [item['subscription_id'] for item in b.call('GET', '/api/watchlist', 1).json()['items']] == [foreign]
    for suffix in ('latest-check', 'history?limit=6', 'events?limit=6'):
        assert b.call('GET', f'/api/watchlist/{foreign}/{suffix}').status_code == 404
        assert b.call('GET', f'/api/watchlist/{own}/{suffix}', 1).status_code == 404
        assert b.call('GET', f'/api/watchlist/{own}/{suffix}').status_code == 200


def test_populated_dashboard_reads_real_saved_checks_restock_and_no_write_side_effects(dashboard_db):
    b = dashboard_db; signup(b)
    mouse = add(b); keyboard = add(b, 'SIM-NEBULA-KEYBOARD')
    executor = MockCheckExecutor(b.databases.app_target)
    for _ in range(3): executor.check(ProductIdentity('mock', 'SIM-ORBIT-MOUSE'))
    for _ in range(2): executor.check(ProductIdentity('mock', 'SIM-NEBULA-KEYBOARD'))
    from backend.app.database.base import Base
    def counts():
        with b.databases.application.connect() as connection:
            return {table.name: connection.scalar(select(func.count()).select_from(table)) for table in Base.metadata.sorted_tables}
    before = counts()
    latest = b.call('GET', f'/api/watchlist/{mouse}/latest-check').json()['check']
    assert latest['availability'] == 'AVAILABLE' and latest['sequence'] == 3 and latest['simulated'] is True
    assert latest['price'] == {'amount': '12.50', 'currency': 'SIM', 'simulated': True}
    history = b.call('GET', f'/api/watchlist/{mouse}/history?limit=6').json()
    assert [row['sequence'] for row in history['items']] == [3, 2, 1]
    event = b.call('GET', f'/api/watchlist/{mouse}/events?limit=6').json()['items']
    assert len(event) == 1 and event[0]['previous_sequence'] == 2 and event[0]['triggering_sequence'] == 3
    unknown = b.call('GET', f'/api/watchlist/{keyboard}/latest-check').json()['check']
    assert unknown['availability'] == 'UNKNOWN' and unknown['error']['code'] == 'TEMPORARY_FAILURE'
    assert counts() == before


def test_never_checked_product_has_no_assumed_stock_or_event(dashboard_db):
    b = dashboard_db; signup(b); subscription = add(b, 'SIM-COMET-BEACON')
    assert b.call('GET', f'/api/watchlist/{subscription}/latest-check').json() == {'check': None}
    for path in ('history', 'events'):
        assert b.call('GET', f'/api/watchlist/{subscription}/{path}?limit=6').json() == {'items': [], 'next_cursor': None}


@pytest.mark.parametrize('state', ['expired', 'revoked'])
def test_dashboard_reads_reject_expired_or_revoked_cookies(dashboard_db, state):
    b = dashboard_db; signup(b); subscription = add(b)
    with b.databases.application.begin() as connection:
        now = connection.scalar(select(func.clock_timestamp()))
        values = {'revoked_at': now} if state == 'revoked' else {'created_at': now-timedelta(seconds=180), 'expires_at': now-timedelta(seconds=1)}
        connection.execute(update(AuthSession).where(AuthSession.user_id == b.users[0]).values(**values))
    for path in ['/api/watchlist'] + [f'/api/watchlist/{subscription}/{suffix}' for suffix in ('latest-check', 'history?limit=6', 'events?limit=6')]:
        response = b.call('GET', path)
        assert response.status_code == 401
        assert 'subscription_id' not in response.text


def test_dashboard_read_preserves_entries_after_current_capacity_reduction(dashboard_db):
    from backend.app.watchlist.config import WatchlistSettings
    b = dashboard_db; signup(b); add(b); add(b, 'SIM-NEBULA-KEYBOARD')
    b.app.state.watchlist_settings = WatchlistSettings(1)
    result = b.call('GET', '/api/watchlist')
    assert result.status_code == 200
    assert result.json()['capacity'] == 1 and len(result.json()['items']) == 2


def test_dashboard_read_preserves_valid_unicode_code_point_labels(dashboard_db):
    b = dashboard_db; signup(b)
    label = '😀' * 120
    response = b.call('POST', '/api/watchlist', json={'product_id': 'SIM-ORBIT-MOUSE', 'label': label})
    assert response.status_code == 201
    result = b.call('GET', '/api/watchlist')
    assert result.status_code == 200 and result.json()['items'][0]['label'] == label
