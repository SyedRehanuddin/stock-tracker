"""Real identities, never real requests: guarded owner admission and empty streams."""
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, event, func, select, update
from sqlalchemy.orm import Session

from backend.app.database import migrations as m
from backend.app.database.models import ObservationStream, Product, User, UserSubscription, StockCheckAttempt
from backend.app.real_checks.models import RealCheckJob
from backend.app.quotas.models import ProviderQuotaReservation,ProviderQuotaWindow
from backend.tests.integration.test_watchlist_postgresql import watch
from backend.tests.integration.test_browser_auth_postgresql import browser_db

pytestmark = pytest.mark.db_integration
ASIN = 'B0GQTSHLLR'


@pytest.fixture
def amazon(watch):
    with watch.databases.application.connect() as c:
        initial = set(c.scalars(select(Product.id)))
    try:
        yield watch
    finally:
        with watch.databases.migration.begin() as c:
            m.assert_identity(c, watch.databases.migration_target)
            products = select(Product.id).where(Product.id.not_in(initial), Product.namespace == 'amazon-in',
                Product.external_id.in_([ASIN, 'B0DRD8D59Z']), Product.simulated.is_(False))
            c.execute(delete(UserSubscription).where(UserSubscription.user_id.in_(watch.users), UserSubscription.product_id.in_(products)))
            c.execute(delete(ObservationStream).where(ObservationStream.product_id.in_(products)))
            c.execute(delete(Product).where(Product.id.in_(products)))


def add(w, who=0, **body):
    return w.call('post', '/api/watchlist/amazon', who=who,
        json={'input': ASIN, 'country': 'in', 'pin': '700001'} | body)


def test_canonical_dormant_owned_product_and_empty_native_stream(amazon):
    r = add(amazon, input='https://www.amazon.in/dp/b0gqtshllr?tag=example', label='  Earbuds  ')
    assert r.status_code == 201, r.text
    row = r.json()
    assert row['label'] == 'Earbuds'
    assert row['product'] == {'namespace': 'amazon-in', 'product_id': ASIN,
        'display_name': 'Amazon India · ' + ASIN, 'simulated': False,
        'context': {'seller_id': None, 'condition': None, 'delivery_region': 'PIN:700001'}}
    assert not any(k in r.text for k in ['price', 'availability', 'image', 'user_id'])
    sid = row['subscription_id']
    assert amazon.call('get', '/api/watchlist').json()['items'] == [row]
    assert amazon.call('get', '/api/watchlist/' + sid).json() == row
    assert amazon.call('get', '/api/watchlist/' + sid + '/tracking').json()['paused'] is True
    with Session(amazon.databases.application) as s:
        sub = s.get(UserSubscription, UUID(sid))
        stream = s.scalar(select(ObservationStream).where(ObservationStream.product_id == sub.product_id))
        assert stream.provider_id == 'clair' and stream.tracking_context == 'PIN:700001'
        assert stream.baseline_version == 'clair-pin-provider-receipt-v1' and stream.simulated is False
        assert s.scalar(select(func.count()).select_from(StockCheckAttempt)) == 0
        assert s.scalar(select(func.count()).select_from(RealCheckJob)) == 0
        assert s.scalar(select(func.count()).select_from(ProviderQuotaReservation)) == 0
        assert s.scalar(select(func.count()).select_from(ProviderQuotaWindow)) == 0
        stream_id=stream.id
    from backend.app.real_checks.provider_execution import ProviderChecks
    with ProviderChecks(amazon.databases.app_target) as jobs:
        assert jobs.admit(stream_id) is None  # A dormant subscription cannot become a due job.


@pytest.mark.parametrize('body', [
    {'input': 'https://amazon.in.evil.invalid/dp/' + ASIN}, {'input': 'http://amazon.in/dp/' + ASIN},
    {'input': 'https://user@amazon.in/dp/' + ASIN}, {'input': 'https://amazon.in:443/dp/' + ASIN},
    {'input': 'https://amazon.in/dp/%42' + ASIN[1:]}, {'input': 'https://127.0.0.1/'},
    {'input': 'bad'}, {'input': 'x'*2049}, {'pin': '000001'}, {'pin': '７００００１'},
    {'pin': 700001}, {'pin': '70000'}, {'country': 'us'}, {'country': 'IN'},
    {'provider': 'arbitrary'}, {'user_id': str(uuid4())}, {'context': {}}, {'label': 'x\ny'},
])
def test_invalid_input_has_static_error_and_no_writes(amazon, body):
    response = add(amazon, **body)
    assert response.status_code == 422 and response.json() == {'detail': 'Invalid request.'}
    assert amazon.call('get', '/api/watchlist').json()['items'] == []


def test_sharing_exact_context_and_separating_pins(amazon):
    a = add(amazon).json(); b = add(amazon, who=1, label='Other').json()
    c = add(amazon, pin='110001').json()
    assert len({a['subscription_id'], b['subscription_id'], c['subscription_id']}) == 3
    with Session(amazon.databases.application) as s:
        assert s.scalar(select(func.count()).select_from(Product).where(Product.namespace == 'amazon-in')) == 2
        assert s.scalar(select(func.count()).select_from(ObservationStream)) == 2
    assert amazon.call('get', '/api/watchlist/' + a['subscription_id'], who=1).status_code == 404
    assert amazon.call('patch', '/api/watchlist/' + a['subscription_id'], who=1, json={'label': 'intrude'}).status_code == 404


def test_concurrent_distinct_owners_share_one_product_and_empty_stream(amazon):
    with ThreadPoolExecutor(max_workers=2) as pool:
        codes=list(pool.map(lambda owner:add(amazon,who=owner).status_code,range(2)))
    assert codes==[201,201]
    with Session(amazon.databases.application) as s:
        assert s.scalar(select(func.count()).select_from(ObservationStream))==1
        assert s.scalar(select(func.count()).select_from(Product).where(Product.namespace=='amazon-in'))==1


def test_concurrent_duplicate_and_shared_capacity(amazon):
    with ThreadPoolExecutor(max_workers=2) as pool:
        codes = list(pool.map(lambda _: add(amazon).status_code, range(2)))
    assert sorted(codes) == [201, 409]
    from backend.app.watchlist.config import WatchlistSettings
    amazon.app.state.watchlist_settings = WatchlistSettings(1)
    assert amazon.add().status_code == 409
    assert add(amazon, pin='110001').status_code == 409
    with Session(amazon.databases.application) as s:
        assert s.scalar(select(func.count()).select_from(ObservationStream)) == 1


def test_real_tracking_cannot_be_activated_through_settings(amazon):
    sid = add(amazon).json()['subscription_id']
    for body in [{'paused': False}, {'interval_seconds': 60}, {'paused': True}]:
        assert amazon.call('patch', '/api/watchlist/' + sid + '/tracking', json=body).status_code == 409
    assert amazon.call('get', '/api/watchlist/' + sid + '/tracking').json()['paused'] is True


def test_failure_after_stream_insert_rolls_back_all_admission(amazon):
    def fail(session, context, instances):
        if any(isinstance(obj, UserSubscription) for obj in session.new):
            raise RuntimeError('PRIVATE_SYNTHETIC_FAILURE')
    event.listen(Session, 'before_flush', fail)
    try: r = add(amazon)
    finally: event.remove(Session, 'before_flush', fail)
    assert r.status_code == 503 and 'PRIVATE_SYNTHETIC_FAILURE' not in r.text
    with Session(amazon.databases.application) as s:
        assert s.scalar(select(func.count()).select_from(ObservationStream)) == 0
        assert s.scalar(select(func.count()).select_from(Product).where(Product.namespace == 'amazon-in')) == 0


def test_disabled_owner_and_unauthenticated_admission_fail(amazon):
    assert amazon.clients[0].post('/api/watchlist/amazon', json={'input': ASIN, 'country': 'in', 'pin': '700001'}).status_code == 401
    with amazon.databases.application.begin() as c:
        c.execute(update(User).where(User.id == amazon.users[0]).values(status='DISABLED'))
    assert add(amazon).status_code == 401


@pytest.mark.parametrize('content', [
    '{"input":"B0GQTSHLLR","input":"B0DRD8D59Z","country":"in","pin":"700001"}',
    '{"input":NaN,"country":"in","pin":"700001"}',
])
def test_duplicate_or_invalid_json_is_rejected(amazon, content):
    r = amazon.clients[0].post('/api/watchlist/amazon', headers=amazon.headers() | {'Content-Type': 'application/json'}, content=content)
    assert r.status_code == 422 and r.json() == {'detail': 'Invalid request.'}


def test_bounded_body_and_no_query_overrides(amazon):
    r = amazon.clients[0].post('/api/watchlist/amazon', headers=amazon.headers() | {'Content-Type': 'application/json'}, content=' ' * 16385)
    assert r.status_code == 413
    assert amazon.call('post', '/api/watchlist/amazon?pin=110001', json={'input': ASIN, 'pin': '700001', 'country': 'in'}).status_code == 422


def test_cookie_onboarding_requires_same_origin_session_csrf(browser_db):
    b = browser_db
    assert b.signup().status_code == 201
    assert b.login().status_code == 200
    data = {'input': ASIN, 'country': 'in', 'pin': '700001'}
    client = b.clients[0]
    for headers in [{}, {'Origin': 'https://evil.invalid', 'X-CSRF-Token': b.csrf()},
                    {'Origin': 'https://localhost:5173', 'X-CSRF-Token': 'invalid'}]:
        assert client.post('/api/watchlist/amazon', headers=headers, json=data).status_code == 403
    # Do not create an orphan that the original browser fixture cannot own:
    # wrap the successful path in a transaction failure, still proving CSRF
    # reached admission rather than mutating through an unauthenticated bypass.
    def fail(session, context, instances):
        if any(isinstance(obj, UserSubscription) for obj in session.new): raise RuntimeError('SYNTHETIC_ROLLBACK')
    event.listen(Session, 'before_flush', fail)
    try: assert b.call('POST', '/api/watchlist/amazon', json=data).status_code == 503
    finally: event.remove(Session, 'before_flush', fail)
