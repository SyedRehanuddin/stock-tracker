"""Offline parsing cannot authorize monitoring; guarded fictional test data only."""
from datetime import UTC, datetime
import hashlib
from uuid import uuid4

import pytest
from sqlalchemy import delete, event, select

from backend.app.database import migrations as m
from backend.app.database.base import Base
from backend.app.database.models import Product, UserSubscription
from backend.app.observations.execution import MockCheckExecutor, CheckExecutionError
from backend.app.products.normalization import normalize_amazon_in_product
from backend.app.providers.models import OfferContext
from backend.app.scheduler.service import Scheduler
from backend.tests.integration.test_watchlist_postgresql import watch
from backend.tests.integration.test_auth_http import local_server, request

pytestmark = pytest.mark.db_integration


def snapshot(w):
    """Compare all table contents without rendering private session/credential rows."""
    with w.databases.application.connect() as c:
        m.assert_identity(c, w.databases.app_target)
        result = {}
        for table in Base.metadata.sorted_tables:
            records = c.execute(select(table).order_by(*table.primary_key.columns)).all()
            result[table.name] = (len(records), hashlib.sha256(repr(records).encode()).hexdigest())
        return result


@pytest.mark.parametrize('payload', [
    {'namespace': 'amazon-in', 'product_id': 'B0TEST0001'},
    {'product_id': 'B0TEST0001'},
    {'product_id': 'https://www.amazon.in/dp/B0TEST0001'},
    {'namespace': 'amazon-in', 'product_id': 'SIM-ORBIT-MOUSE'},
    {'product_id': 'SIM-ORBIT-MOUSE', 'url': 'https://www.amazon.in/dp/B0TEST0001'},
])
def test_mock_watchlist_rejects_amazon_inputs_without_any_table_changes(watch, payload):
    before = snapshot(watch)
    response = watch.call('post', '/api/watchlist', json=payload)
    assert response.status_code == 422
    assert response.json() == {'detail': 'Invalid request.'}
    assert snapshot(watch) == before


def test_normalization_preserves_existing_shared_products_subscriptions_and_catalog(watch):
    a = watch.add(product='SIM-ORBIT-MOUSE', label='Fictional first owner').json()
    b = watch.add(who=1, product='SIM-ORBIT-MOUSE', label='Fictional other owner').json()
    before = snapshot(watch)
    def denied(*args, **kwargs):
        raise AssertionError('Pure normalization issued SQL')
    event.listen(watch.databases.application, 'before_cursor_execute', denied)
    try:
        for value in ('B0TEST0001', 'https://m.amazon.in/gp/aw/d/B0TEST0001',
            'https://amazon.in/Fictional-Item/dp/B0TEST0001?tag=fictional-21'):
            assert normalize_amazon_in_product(value).identity.product_id == 'B0TEST0001'
    finally:
        event.remove(watch.databases.application, 'before_cursor_execute', denied)
    assert snapshot(watch) == before
    assert watch.call('get', '/api/watchlist').json()['items'] == [a]
    assert watch.call('get', '/api/watchlist', who=1).json()['items'] == [b]
    catalog = watch.call('get', '/api/mock-catalog').json()
    assert {(p['namespace'], p['product_id']) for p in catalog} == {
        ('mock', 'SIM-ORBIT-MOUSE'), ('mock', 'SIM-NEBULA-KEYBOARD'), ('mock', 'SIM-COMET-BEACON')}
    assert all(p['simulated'] and p['context'] == {
        'seller_id': None, 'delivery_region': None, 'condition': None} for p in catalog)


def test_executor_and_manual_cli_cannot_turn_normalization_into_events_or_outbox(watch, monkeypatch, capsys):
    from backend.app.observations import check
    before = snapshot(watch)
    amazon = normalize_amazon_in_product('B0TEST0001').identity
    with pytest.raises(CheckExecutionError, match='Unsupported simulated product or offer context'):
        MockCheckExecutor(watch.databases.app_target).check(amazon, OfferContext())
    monkeypatch.setattr(check, 'operator_target', lambda *a, **kw: watch.databases.app_target)
    for value in ('B0TEST0001', 'https://www.amazon.in/dp/B0TEST0001'):
        assert check.main(['--target', 'test', '--product-id', value]) == 1
        output = capsys.readouterr()
        assert output.out == '' and value not in output.err and 'Traceback' not in output.err
    assert snapshot(watch) == before


def test_real_scheduler_ignores_unapproved_non_mock_product_and_leaves_every_table_intact(watch):
    # Trusted test-only DML demonstrates that storage alone does not authorize execution.
    product_id, subscription_id = uuid4(), uuid4()
    amazon = normalize_amazon_in_product('B0TEST0001').identity
    with watch.databases.application.begin() as c:
        m.assert_identity(c, watch.databases.app_target)
        c.execute(Product.__table__.insert().values(id=product_id, namespace=amazon.namespace,
            external_id=amazon.product_id, display_name='[UNVERIFIED] Fictional identity', simulated=False))
        c.execute(UserSubscription.__table__.insert().values(id=subscription_id,
            user_id=watch.users[0], product_id=product_id))
    try:
        before = snapshot(watch)
        result = Scheduler(watch.databases.app_target, clock=lambda: datetime(2030, 1, 1, tzinfo=UTC)).cycle()
        assert result.status == 'idle' and result.persisted_checks == 0
        assert result.due_subscriptions_considered == 0
        assert snapshot(watch) == before
        with pytest.raises(CheckExecutionError):
            MockCheckExecutor(watch.databases.app_target).check(amazon, OfferContext())
        assert snapshot(watch) == before
    finally:
        with watch.databases.application.begin() as c:
            m.assert_identity(c, watch.databases.app_target)
            c.execute(delete(UserSubscription).where(UserSubscription.id == subscription_id))
            c.execute(delete(Product).where(Product.id == product_id))


def test_actual_loopback_http_rejects_normalized_and_url_watchlist_inputs(watch):
    before = snapshot(watch)
    with local_server(watch.databases.app_target.settings) as base:
        assert request(base, '/health')[0] == 200
        for payload in ({'namespace': 'amazon-in', 'product_id': 'B0TEST0001'},
            {'product_id': 'https://www.amazon.in/dp/B0TEST0001'}):
            status, data, _ = request(base, '/api/watchlist', method='POST',
                payload=payload, token=watch.tokens[0])
            assert status == 422 and data == {'detail': 'Invalid request.'}
        assert request(base, '/api/watchlist', token=watch.tokens[0])[1]['items'] == []
        assert len(request(base, '/api/mock-catalog')[1]) == 3
        assert request(base, '/api/auth/me', token=watch.tokens[0])[0] == 200
    assert snapshot(watch) == before
