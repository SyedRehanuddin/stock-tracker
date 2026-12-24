"""Metadata stored in the guarded test DB remains withheld from native owner reads."""
from decimal import Decimal

import pytest
from sqlalchemy import select, update

from backend.app.browser.security import SESSION_COOKIE
from backend.app.database import models as db
from backend.tests.integration.test_saved_watchlist_history_postgresql import private_client
from backend.tests.integration.test_clair_tracking_postgresql import native
from backend.tests.integration.test_clair_one_shot_postgresql import shot
from backend.tests.integration.test_amazon_onboarding_postgresql import amazon
from backend.tests.integration.test_watchlist_postgresql import watch
from backend.tests.integration.test_provider_quotas_postgresql import quota
from backend.tests.integration.test_clair_usd_postgresql import usd_wire
from backend.tests.integration.test_recurring_checks_postgresql import local_database_only

pytestmark = pytest.mark.db_integration


@pytest.mark.parametrize('optional', [False, True])
def test_native_receipt_preserves_exact_price_and_withholds_unapproved_metadata(native, optional):
    w = native
    assert w.databases.app_target.database == 'stocktracker_v2_test'
    assert w.run_native_fixture(4299)[0].status == 'PERSISTED'
    if optional:
        # Explicitly fictional metadata in an isolated test fixture, not a source-use grant.
        with w.databases.migration.begin() as c:
            c.execute(update(db.StockCheckAttempt).where(db.StockCheckAttempt.stream_id == w.stream).values(
                source_product_name='Fictional fixture product title', image_url='https://m.media-amazon.com/images/I/fictional-only.jpg',
                reference_price_amount=Decimal('4999'), reference_price_currency='INR', reference_price_kind='MRP',
                customer_rating=Decimal('4.2'), ratings_count=2313))
    with w.databases.application.connect() as c:
        before = dict(c.execute(select(db.StockCheckAttempt.__table__).where(db.StockCheckAttempt.stream_id == w.stream)).mappings().one())
    path = f'/api/watchlist/{w.sub}/clair-private/history-pages?stream_id={w.stream}'
    with private_client(w) as client:
        client.cookies.set(SESSION_COOKIE, w.watch.tokens[0])
        response = client.get(path)
        assert response.status_code == 200
        value = response.json()
        assert value['latest_point']['price'] == {'amount': '4299', 'currency': 'INR'}
        assert value['extrema']['lowest'] == value['extrema']['highest'] == value['latest_point']['price']
        assert value['extrema']['price_count'] == value['extrema']['observation_count'] == 1
        assert value['pin'] == '700001' and value['source_origin'] == 'NATIVE_HTTPS'
        for field in ('Fictional fixture product title', 'fictional-only.jpg', 'image_url', 'ratings_count', 'reference_price', 'discount_percentage'):
            assert field not in response.text
        client.cookies.set(SESSION_COOKIE, w.watch.tokens[1])
        assert client.get(path).status_code == 404
    with w.databases.application.connect() as c:
        after = dict(c.execute(select(db.StockCheckAttempt.__table__).where(db.StockCheckAttempt.stream_id == w.stream)).mappings().one())
        assert before == after
        assert c.scalar(select(db.UserSubscription.status).where(db.UserSubscription.id == w.sub)) == 'PAUSED'


def test_unknown_latest_receipt_never_uses_prior_price_as_current(native):
    w = native
    w.run_native_fixture(4299)
    w.run_native_fixture(state='UNKNOWN')
    with private_client(w) as client:
        client.cookies.set(SESSION_COOKIE, w.watch.tokens[0])
        response = client.get(f'/api/watchlist/{w.sub}/clair-private/history-pages?stream_id={w.stream}')
        assert response.status_code == 200
        value = response.json()
        assert value['latest_point']['availability'] == 'UNKNOWN'
        assert value['latest_point']['price'] is None
        assert value['last_successful_price_point']['price'] == {'amount': '4299', 'currency': 'INR'}
        assert value['last_successful_point']['sequence'] == 1
        assert value['extrema']['price_count'] == 1
