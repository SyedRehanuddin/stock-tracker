"""The tracker for several users, on the separate test database with made-up services."""
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
import json
import re
import secrets
from threading import Barrier
from time import sleep
from uuid import uuid4

from fastapi.testclient import TestClient
import httpx2
import pytest
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from backend.app import hosted
from backend.app.auth.models import AuthSession, PasswordCredential
from backend.app.auth.security import hash_password, token_digest
from backend.app.database import migrations as m
from backend.app.database.models import AccountStatus, User
from backend.app.main import create_app
from backend.app.tracker import limits, providers, showcase
from backend.app.tracker.checker import NEVER, Checker
from backend.app.tracker.models import (
    TrackerAlert, TrackerChoices, TrackerDetail, TrackerEmail, TrackerFact, TrackerItem, TrackerPrice, TrackerPurchase, TrackerTelegram, TrackerUsage, TrackerWatch,
)

pytestmark = pytest.mark.db_integration
ASIN, OTHER, PIN = 'B0TESTAAA1', 'B0TESTAAA2', '700001'
FLIPKART, PHOTO = 'itmfb2d6b6ac46c9-ACCHH98VEHBAHRYH', 'https://m.media-amazon.com/images/I/51LRQwB1VhL._SL1500_.jpg'
KEYS = {'BRIGHTDATA_API_KEY': 'b', 'CLAIR_API_KEY': 'c', 'ASA_API_KEY': 'a', 'SERPAPI_API_KEY': 'f', 'TELEGRAM_BOT_TOKEN': 't'}


class Internet:
    """Answers like the four real services."""
    def __init__(self):
        self.price, self.stock, self.pin_price = 1000, 'In stock', None
        self.left, self.telegram_works, self.clair_works, self.asa_works, self.scrapedo_works = 5000, True, True, True, True
        self.variant = 'ACCFIRSTONESHOWN'  # What Flipkart shows when a link names no colour or size.
        self.requests, self.messages, self.updates, self.more = [], [], [], {}
        self.flipkart_more, self.flipkart_page = {}, {}
        self.delivered = True  # By Flipkart, to the PIN code that is asked about.
        self.prices, self.names = {}, {}  # For one product code. A price of None is sold out.
        self.fuller, self.fuller_works, self.fuller_asked = {}, True, 0
        self.bright_works, self.serpapi_works, self.quick_price, self.shown = True, True, None, None  # shown: the product Amazon really opens

    def count(self, host):
        return sum(r.url.host == host and r.url.path != '/trials/free_tier' for r in self.requests)

    def __call__(self, request):
        self.requests.append(request)
        host, path = request.url.host, request.url.path
        if path == '/trials/free_tier':
            return httpx2.Response(200, json={'is_enabled': True, 'left_credits': self.left})
        price = self.price if self.stock == 'In stock' else None
        if host == 'api.brightdata.com':
            if not self.bright_works:
                return httpx2.Response(500, json={})
            asin = json.loads(request.content)[0]['url'].rsplit('/', 1)[1]
            stock = self.stock
            if asin in self.prices:
                price = self.prices[asin]
                stock = 'In stock' if price else 'Currently unavailable'
            if asin.startswith('itm'):
                asin, _, variant = asin.partition('?pid=')
                variant = variant or self.variant
                return httpx2.Response(200, json=[{'sku': asin[3:].upper(), 'variant_id': variant, 'name': self.names.get(asin, 'Flipkart product'), 'price': price, 'currency': 'INR',
                                                   'availability': 1 if price else 2} | self.flipkart_more])
            fuller = request.url.params['dataset_id'] == providers.BRIGHTDATA_FULLER
            self.fuller_asked += fuller
            if fuller and not self.fuller_works:
                return httpx2.Response(500, json={})
            return httpx2.Response(200, json=[{'asin': asin, 'title': self.names.get(asin, 'Test product'), 'final_price': price,
                                               'currency': 'INR', 'availability': stock} | self.more | (self.fuller if fuller else {})])
        local = self.pin_price or price
        if host == 'api.clair.im':
            query = request.url.params
            return httpx2.Response(200 if self.clair_works else 429, json={'product': {'asin': query['asin'],
                'title': 'Test product', 'price': local, 'currency': 'INR', 'availability': self.stock,
                'delivery_location': f"Kolkata {query['zip_code']}"}})
        if host == 'api.amazonscraperapi.com':
            query = request.url.params
            return httpx2.Response(200 if self.asa_works else 502, json={'asin': query['query'], 'title': 'Test product',
                'price': local, 'currency': 'INR', 'stock': self.stock,
                'delivery_location': {'zip_code': query['zip_code']}})
        if host == 'serpapi.com':
            query = request.url.params
            local = next((found for code, found in self.prices.items() if code.endswith(query['product_id'])), local)
            local = self.quick_price or local
            return httpx2.Response(200 if self.serpapi_works else 429, json={'search_information': {'delivery_zip': query.get('delivery_zip')}, 'product_results': {
                'product_id': query['product_id'], 'title': next((name for code, name in self.names.items() if code.startswith('itm')), 'Flipkart product'), 'price': f'₹{local}', 'extracted_price': local,
                'stock': 'In stock' if local else 'Out of stock', 'deliverable': self.delivered, **self.flipkart_page,
                'variants': [{'title': 'Color', 'items': [{'name': 'Pink', 'selected': True}]}]}})
        if host == 'api.scrape.do':
            query = request.url.params
            return httpx2.Response(200 if self.scrapedo_works else 502, json={'asin': query['asin'], 'name': 'Test product', 'price': self.quick_price or local,
                'technical_details': {'ASIN': self.shown or query['asin']}, 'images': [{'url': PHOTO}], 'sold_by': 'Quick shop',
                'currency': 'INR', 'in_stock': self.stock == 'In stock', 'shipping_info': [f"Deliver to Kolkata {query['zipcode']}"]})
        if host == 'api.github.com':
            return httpx2.Response(204)
        assert host == 'api.telegram.org'
        body = json.loads(request.content)
        if path.endswith('getMe'):
            return httpx2.Response(200, json={'ok': True, 'result': {'username': 'test_bot'}})
        if path.endswith('getUpdates'):
            self.updates = [u for u in self.updates if u['update_id'] >= body.get('offset', 0)]
            return httpx2.Response(200, json={'ok': True, 'result': self.updates})
        if not self.telegram_works:
            return httpx2.Response(500, json={'ok': False})
        self.messages.append((body['chat_id'], body['text']))
        return httpx2.Response(200, json={'ok': True, 'result': {}})


class World:
    def __init__(self, databases, http, client, internet, users, tokens):
        self.databases, self.http, self.client, self.internet = databases, http, client, internet
        self.users, self.tokens, self.lines = users, tokens, []

    def call(self, method, path, who=0, **options):
        return self.client.request(method, '/api/tracker' + path, headers={'Authorization': 'Bearer ' + self.tokens[who]},
                                   **options)

    def add(self, who=0, product=ASIN, **options):
        return self.call('POST', '/products', who, json={'product': product} | options)

    def link(self, who=0, chat=None):
        code = self.call('POST', '/telegram/link', who).json()['url'].split('start=')[1]
        self.internet.updates.append({'update_id': len(self.internet.requests), 'message': {
            'text': '/start ' + code, 'chat': {'id': chat or 100 + who, 'type': 'private'}}})
        assert self.call('POST', '/telegram/confirm', who).json() == {'linked': True}

    def checker(self):
        return Checker(self.databases.application, self.http, KEYS, out=self.lines.append)

    def run(self):
        """Make everything due, then do one scheduled run."""
        with self.databases.application.begin() as c:
            c.execute(update(TrackerItem).values(next_check_at=datetime.now(UTC) - timedelta(minutes=1)))
        return self.checker().run()

    def scalar(self, statement):
        with Session(self.databases.application) as session:
            return session.scalar(statement)


def wipe(databases, users):
    with databases.application.begin() as c:
        m.assert_identity(c, databases.app_target)
        for table in (TrackerAlert, TrackerPurchase, TrackerWatch, TrackerPrice, TrackerDetail, TrackerFact, TrackerItem, TrackerTelegram, TrackerEmail, TrackerUsage, TrackerChoices):
            c.execute(delete(table))
        for table in (AuthSession, PasswordCredential):
            c.execute(delete(table).where(table.user_id.in_(users)))
        c.execute(delete(User).where(User.id.in_(users)))


@pytest.fixture
def world(databases, monkeypatch):
    monkeypatch.setattr(limits, 'SPECS_ASKS_PER_MONTH', 0)  # It has a test of its own.
    monkeypatch.setattr(showcase, 'PRODUCTS', ())  # Otherwise every run here would check the demo too.
    users, tokens = [uuid4() for _ in range(3)], [secrets.token_urlsafe(32) for _ in range(3)]
    now = datetime.now(UTC)
    wipe(databases, users)
    with databases.application.begin() as c:
        for user, token in zip(users, tokens):
            c.execute(User.__table__.insert().values(id=user, email=f'fictional-tracker-{user.hex}@example.com'))
            c.execute(PasswordCredential.__table__.insert().values(user_id=user, password_hash=hash_password('Fictional tracker password 42!')))
            c.execute(AuthSession.__table__.insert().values(id=uuid4(), user_id=user, token_digest=token_digest(token),
                                                            created_at=now, expires_at=now + timedelta(hours=1)))
    internet = Internet()
    app = create_app(database_settings=databases.app_target.settings)
    try:
        with httpx2.Client(transport=httpx2.MockTransport(internet)) as http, TestClient(app) as client:
            app.state.tracker_client, app.state.tracker_keys = http, KEYS
            yield World(databases, http, client, internet, users, tokens)
    finally:
        wipe(databases, users)


def test_one_check_serves_every_user_and_each_gets_their_own_alert(world):
    world.add(0, target='1000'); world.add(1, target='900'); world.add(2)
    for who in range(3):
        world.link(who)
    assert world.run() == {'due': 1, 'checked': 1, 'failed': 0, 'alerts_sent': 1, 'alerts_waiting': 0,
                           'emails_sent': 0, 'emails_waiting': 0}
    assert world.internet.count('api.brightdata.com') == 1
    assert [chat for chat, _ in world.internet.messages] == [100]
    world.run()
    assert len(world.internet.messages) == 1  # The same price is not announced twice.
    world.internet.price = 890
    world.run()
    assert sorted(chat for chat, _ in world.internet.messages[1:]) == [100, 101, 102]


def test_products_belong_to_their_owner(world):
    mine = world.add(0, target='1,500', pin=PIN).json()
    assert mine['target'] == '1500.00' and mine['pin'] == PIN and mine['price'] is None
    path = '/products/' + mine['id']
    for method, extra in (('PATCH', ''), ('DELETE', ''), ('GET', '/history'), ('POST', '/check')):
        options = {'json': {'target': '1'}} if method == 'PATCH' else {}
        assert world.call(method, path + extra, 1, **options).status_code == 404
    assert world.call('GET', '/products', 1).json()['items'] == []
    assert world.client.get('/api/tracker/products').status_code == 401
    assert world.call('PATCH', path, json={'target': None}).json()['target'] is None
    assert world.call('DELETE', path).status_code == 204
    assert world.call('GET', '/products').json()['items'] == []
    assert world.run()['due'] == 0  # Nobody watches it, so it costs nothing.


def test_product_limits_hold_even_for_simultaneous_requests(world, monkeypatch):
    assert world.add(product='https://www.amazon.com/dp/' + ASIN).status_code == 422
    assert world.add(pin='12').status_code == 422 and world.add(target='-5').status_code == 422
    codes = [f'B0TESTBBB{n}' for n in range(8)]
    with ThreadPoolExecutor(8) as pool:
        statuses = list(pool.map(lambda code: world.add(product=code).status_code, codes))
    assert statuses.count(201) == limits.PRODUCTS_PER_USER and set(statuses) == {201, 409}
    monkeypatch.setattr(limits, 'PRODUCTS_IN_TOTAL', 5)
    assert world.add(1, product='B0TESTCCC1').status_code == 409
    used = world.call('GET', '/products').json()['items'][0]['asin']
    assert world.add(1, product=used).status_code == 201  # Already checked for someone else.
    assert world.add(1, product=used).status_code == 409


def test_a_target_is_confirmed_at_the_pin_before_the_alert(world):
    world.add(target='1000', pin=PIN); world.link()
    world.internet.pin_price = 1200
    world.run(); world.run()
    assert world.internet.messages == [] and world.internet.count('api.clair.im') == 1  # Not asked twice.
    world.internet.price, world.internet.pin_price = 950, 980
    world.run()
    assert '₹980.00' in world.internet.messages[0][1] and f'Confirmed for PIN {PIN}' in world.internet.messages[0][1]


def test_pin_checks_move_from_clair_to_asa_and_then_to_an_honest_message(world, monkeypatch):
    world.add(target='1000', pin=PIN); world.link()
    world.internet.clair_works = False
    world.run()
    assert world.internet.count('api.amazonscraperapi.com') == 1 and 'Confirmed for PIN' in world.internet.messages[0][1]
    monkeypatch.setattr(limits, 'CLAIR_PER_USER', 1); monkeypatch.setattr(limits, 'ASA_PER_USER', 1)
    world.internet.price = 900
    world.run()
    assert world.internet.count('api.clair.im') == world.internet.count('api.amazonscraperapi.com') == 1
    assert 'Not confirmed for PIN' in world.internet.messages[1][1]


def test_the_monthly_pin_service_goes_first_and_clair_stands_in(world, monkeypatch):
    monkeypatch.setitem(KEYS, 'SCRAPEDO_API_KEY', 's')
    world.add(target='1000', pin=PIN); world.link()
    world.run()
    assert (world.internet.count('api.scrape.do'), world.internet.count('api.clair.im')) == (1, 0)
    world.internet.price, world.internet.scrapedo_works = 900, False
    world.run()
    assert (world.internet.count('api.scrape.do'), world.internet.count('api.clair.im')) == (2, 1)
    monkeypatch.setattr(limits, 'SCRAPEDO_PER_USER', 2)
    world.internet.price = 800
    world.run()
    assert (world.internet.count('api.scrape.do'), world.internet.count('api.clair.im')) == (2, 2)
    assert len(world.internet.messages) == 3 and all(f'Confirmed for PIN {PIN}' in text for _, text in world.internet.messages)


def test_flipkart_is_asked_whether_it_delivers_to_the_pin(world, monkeypatch):
    link = 'https://www.flipkart.com/x/p/itmfb2d6b6ac46c9'
    mine = world.add(product=link, target='950', pin=PIN).json(); world.link()
    assert mine['pin'] == PIN
    world.run()
    world.internet.price, world.internet.delivered = 940, False
    world.run(); world.run()
    assert world.internet.messages == [] and world.internet.count('serpapi.com') == 1  # Not asked twice.
    world.internet.price, world.internet.delivered = 930, True
    world.run()
    (_, text), = world.internet.messages
    assert f'Confirmed for PIN {PIN}' in text and '₹930.00' in text and world.internet.count('serpapi.com') == 2
    assert world.internet.count('api.clair.im') == world.internet.count('api.amazonscraperapi.com') == 0
    monkeypatch.setattr(limits, 'SERPAPI_PER_USER', 2)
    world.internet.price = 900
    world.run()
    assert f'Not confirmed for PIN {PIN}.' in world.internet.messages[1][1] and world.internet.count('serpapi.com') == 2


def test_checks_stop_before_the_free_credits_run_out(world, monkeypatch):
    world.add(); world.add(product=OTHER)
    world.internet.left = limits.BRIGHTDATA_KEEP_FREE
    assert world.run()['checked'] == 0 and world.internet.count('api.brightdata.com') == 0
    world.internet.left = 5000
    monkeypatch.setattr(limits, 'BRIGHTDATA_PER_MONTH', 1)
    monkeypatch.setattr(Checker.fetch, '__kwdefaults__', {'limit': 1})
    monkeypatch.setattr(Checker.check, '__kwdefaults__', {'limit': 1})
    result = world.run()
    assert (result['checked'], result['failed']) == (1, 1) and world.internet.count('api.brightdata.com') == 1


def test_a_second_request_is_only_for_somebody_who_waits_and_has_a_limit(world, monkeypatch, capsys):
    mine = world.add().json()['id']
    allowed = []

    def slow(client, key, asin, again=None):
        allowed.append(again and again())
        raise providers.CheckFailed('Bright Data took too long')
    monkeypatch.setattr(providers, 'brightdata', slow)
    monkeypatch.setattr(limits, 'SECOND_ASKS_PER_DAY', 1)
    assert [world.call('POST', f'/products/{mine}/check').status_code for _ in range(2)] == [502, 502]
    assert world.run()['failed'] == 1
    assert allowed == [True, False, None]
    # Two checks, one second request and the scheduled one. The refused one was not counted.
    assert world.scalar(select(TrackerUsage.used).where(TrackerUsage.name == f'brightdata:{providers.month()}')) == 4
    assert capsys.readouterr().out.count(f'{ASIN}: FAILED while somebody waited, Bright Data took too long.') == 2


def test_a_link_that_never_worked_is_not_checked_by_itself(world, monkeypatch):
    mine, normal, wrong = world.add().json(), providers.brightdata, {ASIN}
    assert mine['wrong_link'] is False

    def forwarded(client, key, asin, **options):
        if asin in wrong:
            raise providers.WrongLink('Amazon opens a different product for this link')
        return normal(client, key, asin)
    monkeypatch.setattr(providers, 'brightdata', forwarded)
    path = f"/products/{mine['id']}/check"
    assert world.call('POST', path).status_code == 422
    assert world.checker().run()['due'] == 0  # Not now, and not in six hours.
    assert world.scalar(select(TrackerItem.next_check_at)) == NEVER
    assert world.call('GET', '/products').json()['items'][0]['wrong_link'] is True
    wrong.clear()  # "Check now" still tries, and when it works the product is a normal one again.
    seen = world.call('POST', path).json()
    assert seen['price'] == '1000.00' and seen['wrong_link'] is False
    wrong.add(ASIN)  # One that had a price is not given up.
    assert world.call('POST', path).status_code == 422
    assert world.scalar(select(TrackerItem.next_check_at)) < datetime.now(UTC) + timedelta(days=1)


def test_products_are_checked_together_and_one_bad_answer_stops_nothing(world, monkeypatch):
    codes = [f'B0TESTDDD{n}' for n in range(5)]
    for code in codes:
        world.add(product=code)
    meeting, normal = Barrier(5), providers.brightdata

    def together(client, key, asin):
        meeting.wait(timeout=20)  # Passes only when all five are being checked at the same time.
        if asin == codes[0]:
            raise providers.CheckFailed('Bright Data took too long')
        return normal(client, key, asin)
    monkeypatch.setattr(providers, 'brightdata', together)
    result = world.run()
    assert (result['due'], result['checked'], result['failed']) == (5, 4, 1)


def test_a_counter_never_passes_its_limit_when_used_at_once(world):
    checker = world.checker()
    with ThreadPoolExecutor(8) as pool:
        taken = list(pool.map(lambda _: checker._take(('test:limit', 5)), range(16)))
    assert taken.count(True) == 5
    assert checker._take(('test:other', 5), ('test:limit', 5)) is False
    assert world.scalar(select(TrackerUsage.used).where(TrackerUsage.name == 'test:other')) is None


def test_a_failed_alert_is_kept_and_sent_later(world):
    world.add(target='1000'); world.link()
    world.internet.telegram_works = False
    assert world.run()['alerts_waiting'] == 1
    world.internet.telegram_works = True
    assert world.run()['alerts_sent'] == 1 and world.run()['alerts_sent'] == 0
    assert len(world.internet.messages) == 1


def test_an_unclear_answer_changes_nothing_but_the_failure_count(world):
    world.add(target='1000'); world.link()
    world.run()
    world.internet.stock = 'See all buying options'
    assert world.run()['failed'] == 1
    item = world.call('GET', '/products').json()['items'][0]
    assert item['available'] is True and item['failed_checks'] == 1 and item['price'] == '1000.00'
    world.internet.stock = 'Currently unavailable.'
    world.run()
    world.internet.stock = 'In stock'
    world.run()
    assert len(world.internet.messages) == 2  # Target reached, then available again at the target.


def test_check_now_history_and_daily_limit(world):
    watch = world.add().json()['id']
    for price in (1000, 800, 900):
        world.internet.price = price
        answer = world.call('POST', f'/products/{watch}/check')
        assert answer.status_code == 200
    assert (answer.json()['lowest'], answer.json()['highest'], answer.json()['price']) == ('800.00', '1000.00', '900.00')
    assert [p['price'] for p in world.call('GET', f'/products/{watch}/history').json()] == ['1000.00', '800.00', '900.00']
    for _ in range(limits.CHECK_NOW_PER_DAY - 2):  # The first price was no "Check now".
        world.call('POST', f'/products/{watch}/check')
    before = world.internet.count('api.brightdata.com')
    assert world.call('POST', f'/products/{watch}/check').status_code == 429
    assert world.internet.count('api.brightdata.com') == before


def test_the_first_price_of_a_new_product_is_free_once(world, monkeypatch):
    monkeypatch.setattr(limits, 'CHECK_NOW_PER_DAY', 1)
    first, second = world.add().json()['id'], world.add(product=OTHER).json()['id']
    assert world.call('POST', f'/products/{first}/check').status_code == 200
    world.internet.price = None
    assert [world.call('POST', f'/products/{second}/check').status_code for _ in range(3)] == [502, 502, 429]


def test_several_accounts_together_cannot_use_up_the_free_checks(world, monkeypatch):
    monkeypatch.setattr(limits, 'CHECK_NOW_PER_DAY_ALL', 2)
    mine, other = world.add(0).json()['id'], world.add(1, product=OTHER).json()['id']
    assert [world.call('POST', f'/products/{mine}/check').status_code for _ in range(2)] == [200, 200]
    assert world.call('POST', f'/products/{other}/check', 1).status_code == 429
    monkeypatch.setattr(limits, 'BRIGHTDATA_PER_DAY', 3)  # Two are used.
    result = world.run()
    assert (result['due'], result['checked']) == (2, 1) and world.internet.count('api.brightdata.com') == 3
    monkeypatch.setattr(limits, 'NEW_PRODUCTS_PER_DAY_ALL', 2)
    assert world.add(2, product='B0TESTCCC1').status_code == 429
    assert world.add(2).status_code == 201  # Already known, so it costs no extra first check.


def test_one_person_cannot_use_up_the_new_products_of_a_day(world, monkeypatch):
    monkeypatch.setattr(limits, 'NEW_PRODUCTS_PER_DAY', 2)
    ids = [world.add(product=f'B0TESTCCC{n}').json()['id'] for n in range(2)]
    assert world.call('DELETE', '/products/' + ids[0]).status_code == 204  # Removing one gives nothing back.
    refused = world.add(product='B0TESTCCC8')
    assert refused.status_code == 429 and 'You can add 2 products a day' in refused.json()['detail']
    assert world.add(1, product='B0TESTCCC8').status_code == 201
    assert world.add(product='B0TESTCCC8').status_code == 201  # Somebody watches it already, so it costs nothing.
    assert world.scalar(select(TrackerUsage.used).where(TrackerUsage.name == f'new-products:{datetime.now(UTC):%Y-%m-%d}')) == 3


def test_accounts_no_message_can_reach_leave_new_products_for_the_others(world, monkeypatch):
    monkeypatch.setattr(limits, 'NEW_PRODUCTS_UNREACHED', 1)
    world.link(2)
    assert world.add(0, product='B0TESTCCC1').status_code == 201
    refused = world.add(1, product='B0TESTCCC2')
    assert refused.status_code == 429 and 'Connect Telegram' in refused.json()['detail']
    assert world.add(2, product='B0TESTCCC2').status_code == 201
    world.link(1)
    assert world.add(1, product='B0TESTCCC3').status_code == 201


def test_checks_stop_after_a_week_for_somebody_no_message_can_reach(world, monkeypatch):
    def age(days):
        with world.databases.application.begin() as c:
            c.execute(update(TrackerWatch).values(created_at=datetime.now(UTC) - timedelta(days=days)))
    stopped = lambda who=0: [p['stopped'] for p in world.call('GET', '/products', who).json()['items']]  # noqa: E731
    world.link(1)
    mine = world.add(0, target='1000').json()['id']
    world.add(1, product=OTHER)
    age(6)
    assert world.run()['checked'] == 2 and stopped() == [False]
    age(8)
    assert world.run()['checked'] == 1 and stopped() == [True] and stopped(1) == [False]
    assert len(world.call('GET', f'/products/{mine}/history').json()) == 1  # Nothing is deleted.
    assert world.call('POST', f'/products/{mine}/check').status_code == 200 and stopped() == [True]
    monkeypatch.setattr(limits, 'PRODUCTS_IN_TOTAL', 2)
    assert world.add(1, product='B0TESTCCC1').status_code == 201  # Its place is free.
    monkeypatch.setattr(limits, 'PRODUCTS_IN_TOTAL', 60)
    monkeypatch.setattr(showcase, 'PRODUCTS', (ASIN,))
    assert stopped() == [False]  # The demo is always checked.
    monkeypatch.setattr(limits, 'SPECS_ASKS_PER_MONTH', 0)  # It has a test of its own.
    monkeypatch.setattr(showcase, 'PRODUCTS', ())
    world.link(0)
    assert stopped() == [False] and world.run()['checked'] == 3
    assert world.call('DELETE', '/telegram').status_code == 204 and stopped() == [True]
    with world.databases.application.begin() as c:
        c.execute(TrackerEmail.__table__.insert().values(user_id=world.users[0], confirmed_at=func.now()))
    assert stopped() == [True]  # Confirmed by a password link only: no alerts go there.
    with world.databases.application.begin() as c:
        c.execute(update(TrackerEmail).values(since=func.now()))
    assert stopped() == [False]


def test_a_product_shared_with_somebody_reachable_goes_on(world):
    world.link(1)
    world.add(0); world.add(1)
    with world.databases.application.begin() as c:
        c.execute(update(TrackerWatch).values(created_at=datetime.now(UTC) - timedelta(days=30)))
    assert world.run()['checked'] == 1
    assert world.call('GET', '/products').json()['items'][0]['stopped'] is False


def test_more_products_wait_longer_so_the_checks_stay_the_same(world, monkeypatch):
    waits = [limits.check_every(n) for n in range(1, limits.PRODUCTS_IN_TOTAL + 1)]
    assert waits[:30] == [6] * 30 and waits[-1] == 12 and waits == sorted(waits)
    assert all(n * 24 / wait <= limits.CHECKS_PER_DAY for n, wait in enumerate(waits, 1))
    monkeypatch.setattr(limits, 'CHECKS_PER_DAY', 6)
    world.add(); world.add(1); world.add(2, product=OTHER)  # Two products, three people.
    world.run()
    world.run()  # The wait starts after the second look at a new product.
    with Session(world.databases.application) as s:
        for item in s.scalars(select(TrackerItem)):
            assert timedelta(hours=7) < item.next_check_at - item.checked_at < timedelta(hours=8)


def test_the_site_follows_the_demo_products_itself(world, monkeypatch):
    demo = lambda: world.client.get('/api/tracker/demo')  # noqa: E731  No sign-in.
    monkeypatch.setattr(showcase, 'PRODUCTS', ('B0TESTDDD2', 'B0TESTDDD1'))
    monkeypatch.setattr(showcase, 'REMEMBER', 0)
    assert demo().status_code == 200 and demo().json() == []
    assert world.run()['checked'] == 2 and world.run()['checked'] == 2  # The second run finds them, and makes no copies.
    shown = demo().json()
    assert [p['product']['asin'] for p in shown] == ['B0TESTDDD2', 'B0TESTDDD1']
    assert shown[0]['product']['price'] == '1000.00' and len(shown[0]['points']) == 2 and world.internet.messages == []
    monkeypatch.setattr(limits, 'PRODUCTS_IN_TOTAL', 2)
    assert world.add().status_code == 409 and world.add(product='B0TESTDDD1').status_code == 201  # They take places too.
    monkeypatch.setattr(showcase, 'REMEMBER', 300)
    before = demo().json()
    world.internet.price = 900
    world.run()
    assert demo().json() == before  # The database is not asked for every visitor.
    monkeypatch.setattr(showcase, 'REMEMBER', 0)
    monkeypatch.setattr(showcase, 'PRODUCTS', ('B0TESTDDD2',))
    assert [p['product']['price'] for p in demo().json()] == ['900.00']


def test_a_closed_account_frees_its_places(world, monkeypatch):
    monkeypatch.setattr(limits, 'PRODUCTS_IN_TOTAL', 1)
    world.add(0)
    assert world.add(1, product=OTHER).status_code == 409
    with world.databases.application.begin() as c:
        c.execute(update(User).where(User.id == world.users[0]).values(status=AccountStatus.DISABLED))
    assert world.add(1, product=OTHER).status_code == 201


def test_telegram_links_only_the_person_with_the_code_and_can_be_removed(world):
    old = world.call('POST', '/telegram/link').json()['url'].split('start=')[1]
    new = world.call('POST', '/telegram/link').json()['url'].split('start=')[1]
    assert re.fullmatch(r'[A-Za-z0-9_-]{32}', new)
    world.internet.updates = [
        {'update_id': 1, 'message': {'text': '/start ' + old, 'chat': {'id': 9, 'type': 'private'}}},
        {'update_id': 2, 'message': {'text': '/start ' + new, 'chat': {'id': 9, 'type': 'group'}}}]
    assert world.call('POST', '/telegram/confirm').json() == {'linked': False} and world.internet.updates == []
    world.link(0)
    assert world.call('GET', '/products').json()['telegram_linked'] is True
    assert world.call('GET', '/products', 1).json()['telegram_linked'] is False
    world.add(target='1000')
    assert world.call('DELETE', '/telegram').status_code == 204
    assert world.run()['alerts_sent'] == 0 and world.internet.messages == []
    world.link(0)
    assert world.run()['alerts_sent'] == 1  # Nothing was missed while it was not linked.


MORE = {'images': ['https://m.media-amazon.com/images/I/a.jpg'], 'features': ['Loud', 'Small'], 'buybox_seller': 'Shop A',
        'product_details': [{'type': 'Colour', 'value': 'Black'}, {'type': 'Weight', 'value': '4 g'}],
        'bs_rank': 21, 'bs_category': 'In-Ear Headphones', 'bought_past_month': 6000}


def test_details_are_saved_with_the_check_and_only_shown_to_watchers(world):
    watch = world.add().json()['id']
    path = f'/products/{watch}/details'
    empty = world.call('GET', path).json()
    assert empty['checked_at'] is None and empty['photos'] == [] and empty['good_price']['kind'] == 'none'
    world.internet.more = MORE
    world.run()
    full = world.call('GET', path).json()
    assert full['specs'] == [['Colour', 'Black'], ['Weight', '4 g']] and full['rank'] == {'place': 21, 'name': 'In-Ear Headphones'}
    assert (full['seller'], full['bought'], full['good_price']['kind'], full['good_price']['days']) == ('Shop A', 6000, 'early', 1)
    world.internet.more = {'product_details': MORE['product_details'][:1], 'images': 'broken', 'bs_rank': 'x'}
    assert world.run()['checked'] == 1  # Odd extras never spoil a price check.
    later = world.call('GET', path).json()
    assert later['photos'] == full['photos'] and later['specs'] == full['specs']  # Lasting facts stay,
    assert later['seller'] is None and later['rank'] is None  # and changing ones are not repeated as if new.
    assert world.scalar(select(func.count()).select_from(TrackerFact)) == 2
    assert world.internet.count('api.brightdata.com') == 2
    assert world.call('GET', path, 1).status_code == 404 and world.client.get('/api/tracker' + path).status_code == 401


def test_buyer_topics_come_from_one_check_in_three_days(world, monkeypatch):
    path = f"/products/{world.add().json()['id']}/details"
    world.internet.fuller = {'customers_say_topics': [{'topic': 'Sound', 'positive_mentions_count': 30, 'negative_mentions_count': 9}],
                             'variations': [{'name': 'White', 'asin': OTHER, 'price': 950, 'currency': 'INR'}]}
    world.run()
    assert world.internet.fuller_asked == 0 and world.call('GET', path).json()['more'] is None
    assert world.checker().run()['checked'] == 1  # A new product is due again at once, and then waits as usual.
    assert world.checker().run()['due'] == 0
    more = world.call('GET', path).json()['more']
    assert more['topics'] == [{'name': 'Sound', 'liked': 30, 'disliked': 9, 'about': None}]
    assert more['versions'] == [{'asin': OTHER, 'price': '950.00'}] and more['at']
    world.run()
    assert world.internet.fuller_asked == 1 and world.call('GET', path).json()['more'] == more
    monkeypatch.setattr(limits, 'FULLER_EVERY_DAYS', 0)
    world.internet.fuller_works, world.internet.price = False, 940
    before = world.internet.count('api.brightdata.com')
    assert world.run()['checked'] == 1  # The everyday service answers when the fuller one cannot.
    assert world.internet.count('api.brightdata.com') == before + 2 and world.call('GET', path).json()['more'] == more
    monkeypatch.setattr(limits, 'FULLER_PER_DAY', 2)
    before = world.internet.count('api.brightdata.com')
    assert world.run()['checked'] == 1 and world.internet.count('api.brightdata.com') == before + 1


def test_a_bought_product_frees_its_place_and_tells_when_it_gets_cheaper(world):
    world.link(0)
    mine, theirs = world.add(0).json()['id'], world.add(1, product=OTHER).json()['id']
    world.run()
    assert world.call('POST', f'/products/{mine}/bought', 1, json={'paid': '900'}).status_code == 404
    for wrong in ('', 'x', '0', '-4', '1.234'):
        assert world.call('POST', f'/products/{mine}/bought', json={'paid': wrong}).status_code == 422
    bought = world.call('POST', f'/products/{mine}/bought', json={'paid': '1,000'})
    assert bought.status_code == 201
    found = bought.json()
    assert (found['paid'], found['price'], found['usual'], found['days']) == ('1000.00', '1000.00', None, 1) and found['follow_until']
    assert world.call('GET', '/products').json()['items'] == [] and world.call('GET', '/bought').json() == [found]
    assert world.call('GET', '/bought', 1).json() == [] and world.client.get('/api/tracker/bought').status_code == 401
    path = '/bought/' + found['id']
    assert world.call('PATCH', path, 1, json={'paid': '5'}).status_code == world.call('DELETE', path, 1).status_code == 404
    world.internet.price = 980
    assert world.run()['due'] == 2 and world.internet.messages == []  # Still followed. 2% less is not worth a message.
    world.internet.price = 900
    world.run(); world.run()
    [(chat, text)] = world.internet.messages  # Once for each price
    assert chat == 100 and 'Cheaper than you paid' in text and '900' in text and '1,000' in text
    assert any('Cheaper than you paid' == u['text'] for u in world.call('GET', '/updates').json())
    assert world.call('PATCH', path, json={'paid': '850.5'}).json()['paid'] == '850.50'
    with world.databases.application.begin() as c:
        c.execute(update(TrackerPurchase).values(follow_until=datetime.now(UTC) - timedelta(minutes=1)))
    world.internet.price = 500
    assert world.run()['due'] == 1 and len(world.internet.messages) == 1  # Only the one somebody still watches.
    assert world.add(0).status_code == 201  # It can be watched again.
    assert world.call('DELETE', path).status_code == 204 and world.call('GET', '/bought').json() == []


def test_only_a_few_purchases_are_followed_and_the_list_has_an_end(world, monkeypatch):
    monkeypatch.setattr(limits, 'PRODUCTS_PER_USER', 1); monkeypatch.setattr(limits, 'BOUGHT_PER_USER', 2)
    def buy():
        return world.call('POST', f"/products/{world.add().json()['id']}/bought", json={'paid': '10'})
    assert buy().json()['follow_until'] and buy().json()['follow_until'] is None
    assert buy().status_code == 409 and len(world.call('GET', '/products').json()['items']) == 1


def look(world, mine):
    return world.call('POST', f"/products/{mine['id']}/check")


def asked(world):
    return tuple(world.internet.count(host) for host in ('api.scrape.do', 'serpapi.com', 'api.brightdata.com'))


def older(world, hours):
    """As if the last price came that long ago."""
    with world.databases.application.begin() as c:
        c.execute(update(TrackerItem).values(checked_at=datetime.now(UTC) - timedelta(hours=hours)))


@pytest.fixture
def quick(world, monkeypatch):
    monkeypatch.setitem(KEYS, 'SCRAPEDO_API_KEY', 's')
    return world


def test_the_first_look_comes_from_the_quick_service_and_bright_data_follows(quick):
    mine, theirs = quick.add(target='1000').json(), quick.add(product=FLIPKART).json(); quick.link()
    seen = look(quick, mine).json()
    assert (seen['price'], seen['name'], seen['image_url']) == ('1000.00', 'Test product', PHOTO) and asked(quick) == (1, 0, 0)
    assert look(quick, theirs).json()['price'] == '1000.00' and asked(quick) == (1, 1, 0)
    assert quick.call('GET', f"/products/{mine['id']}/details").json()['seller'] == 'Quick shop'
    assert quick.internet.messages == [] and quick.scalar(select(func.count(TrackerFact.id))) == 0
    assert quick.checker().run()['checked'] == 2 and asked(quick) == (1, 1, 2)  # Both are due at once.
    assert ['At or below your target price' in text for _, text in quick.internet.messages] == [True]
    assert quick.checker().run()['due'] == 0
    look(quick, mine)  # A product that has a price asks Bright Data first.
    assert asked(quick) == (1, 1, 3)


@pytest.mark.parametrize('trouble', [{'scrapedo_works': False}, {'shown': OTHER}, {'stock': 'Currently unavailable'}])
def test_a_first_look_without_a_sure_price_asks_bright_data(quick, trouble):
    mine = quick.add().json()
    vars(quick.internet).update(trouble)
    assert look(quick, mine).json()['available'] is ('stock' not in trouble) and asked(quick) == (1, 0, 1)


def test_first_looks_have_their_own_share_and_leave_the_pin_checks_alone(quick, monkeypatch):
    monkeypatch.setattr(limits, 'SCRAPEDO_FIRST_PER_MONTH', 1)
    for product in (ASIN, OTHER):
        assert look(quick, quick.add(product=product).json()).json()['price'] == '1000.00'
    assert asked(quick) == (1, 0, 1)
    quick.link()
    quick.call('PATCH', f"/products/{quick.call('GET', '/products').json()['items'][1]['id']}", json={'target': '900', 'pin': PIN})
    quick.internet.price = 900
    quick.run()
    assert asked(quick)[0] == 2 and any(f'Confirmed for PIN {PIN}' in text for _, text in quick.internet.messages)
    spare = limits.SCRAPEDO_PER_MONTH - 300 - limits.SCRAPEDO_BACKUP_PER_MONTH, limits.SERPAPI_PER_MONTH - limits.SERPAPI_FIRST_PER_MONTH - limits.SERPAPI_BACKUP_PER_MONTH
    assert spare == (450, 120)


def test_the_backup_steps_in_after_two_missed_checks_and_stops_at_its_limit(quick, monkeypatch):
    quick.add(); quick.add(product=FLIPKART); quick.run()
    quick.internet.bright_works = False
    assert quick.run()['failed'] == 2 and asked(quick)[:2] == (0, 0)  # The last price is still new.
    older(quick, limits.BACKUP_AFTER_HOURS + 1)
    assert quick.run()['checked'] == 2 and asked(quick)[:2] == (1, 1)
    assert quick.run()['failed'] == 2 and asked(quick)[:2] == (1, 1)
    monkeypatch.setattr(limits, 'SCRAPEDO_BACKUP_PER_DAY', 1); monkeypatch.setattr(limits, 'SERPAPI_BACKUP_PER_DAY', 1)
    older(quick, limits.BACKUP_AFTER_HOURS + 1)
    assert quick.run()['failed'] == 2 and asked(quick)[:2] == (1, 1)
    quick.internet.bright_works = True
    assert quick.run()['checked'] == 2 and asked(quick)[:2] == (1, 1)


def test_flipkart_specifications_are_asked_for_until_they_are_known(quick, monkeypatch):
    monkeypatch.setattr(limits, 'SPECS_ASKS_PER_MONTH', 3)
    text = 'Functioning silently, this mouse helps you to work without disturbing anyone.'
    mine, details = quick.add(product=FLIPKART).json(), lambda: quick.call('GET', f"/products/{mine['id']}/details").json()
    quick.internet.flipkart_more = {'attributes': [{'key': text, 'value': 'Brand'}]}
    assert quick.run()['checked'] == 1 and asked(quick) == (0, 1, 1)
    assert (details()['about'], details()['specs']) == (text, [])
    quick.internet.flipkart_page = {'specifications': [{'title': 'General', 'items': [{'name': 'Color', 'value': 'Black'}]}]}
    quick.run(); quick.run()
    assert asked(quick) == (0, 2, 3) and (details()['about'], details()['specs']) == (text, [['Color', 'Black']])
    assert quick.scalar(select(func.count(TrackerPrice.id))) == 3  # Only Bright Data's prices are saved.


def test_a_flipkart_product_without_specifications_is_asked_a_few_times_only(quick, monkeypatch):
    monkeypatch.setattr(limits, 'SPECS_ASKS_PER_MONTH', 2)
    quick.add(product=FLIPKART)
    quick.internet.serpapi_works = False
    for _ in range(4):
        assert quick.run()['checked'] == 1
    assert asked(quick) == (0, 2, 4)


def test_the_backup_also_works_when_bright_data_has_no_credit_left(quick):
    mine = quick.add().json(); quick.run()
    quick.internet.left, quick.internet.price = limits.BRIGHTDATA_KEEP_FREE, 990
    assert look(quick, mine).json()['price'] == '990.00' and asked(quick) == (1, 0, 1)


def test_everything_down_changes_nothing_but_the_failure_count(quick):
    mine = quick.add().json(); quick.run()
    quick.internet.bright_works = quick.internet.scrapedo_works = False
    assert look(quick, mine).status_code == 502
    item = quick.call('GET', '/products').json()['items'][0]
    assert (item['price'], item['failed_checks']) == ('1000.00', 1)
    quick.internet.bright_works, quick.internet.shown = False, OTHER  # The backup shows a different product.
    quick.internet.scrapedo_works = True
    assert look(quick, mine).status_code == 502


def test_somebody_who_waits_gets_the_backup_when_bright_data_is_slow(quick, monkeypatch):
    mine = quick.add().json(); quick.run()

    def slow(client, key, asin, again=None):
        assert again() is True
        raise providers.CheckFailed('Bright Data took too long')
    monkeypatch.setattr(providers, 'brightdata', slow)
    quick.internet.price = 980
    assert look(quick, mine).json()['price'] == '980.00' and quick.internet.count('api.scrape.do') == 1


@pytest.mark.parametrize('target, before, backup', [(None, 1000, 900), (None, 1000, 1100), (None, None, 1000), ('950', 1000, 940)])
def test_a_backup_price_alone_never_starts_an_alert(quick, target, before, backup):
    """Another seller's price must not look like a drop, neither when it comes nor when Bright Data's own price is back."""
    internet = quick.internet
    internet.clair_works = internet.asa_works = False
    quick.add(target=target); quick.link()
    if before is None:
        internet.stock = 'Currently unavailable'
    quick.run()
    internet.stock, internet.bright_works, internet.quick_price = 'In stock', False, backup
    older(quick, 11)
    assert quick.run()['checked'] == 1 and quick.call('GET', '/products').json()['items'][0]['price'] == f'{backup}.00'
    assert internet.messages == []
    internet.bright_works = True
    quick.run()
    assert [text.split('\n')[0] for _, text in internet.messages] == (['Back in stock'] if before is None else [])  # That one is true.
    internet.price = 800
    quick.run()
    assert len(internet.messages) == 1 + (before is None) and '₹800.00' in internet.messages[-1][1]


def test_a_reached_target_is_told_during_an_outage_when_a_second_service_agrees(quick):
    internet = quick.internet
    quick.add(target='950'); quick.add(product=FLIPKART, target='950'); quick.link(); quick.run()
    internet.bright_works, internet.price = False, 940
    older(quick, 11)
    quick.run()
    (_, text), = internet.messages  # Flipkart has no second service, so that one waits.
    assert '₹940.00' in text and 'PIN' not in text and internet.count('api.clair.im') == 1 and ASIN in text
    older(quick, 11); quick.run()
    assert len(internet.messages) == 1 and internet.count('api.clair.im') == 1
    internet.bright_works = True
    quick.run()
    assert len(internet.messages) == 2 and 'flipkart.com' in internet.messages[1][1]


def test_a_disagreeing_second_service_stops_the_alert(quick):
    quick.add(target='950', pin=PIN); quick.link(); quick.run()
    quick.internet.bright_works, quick.internet.quick_price = False, 940  # Clair still says 1000.
    older(quick, 11)
    quick.run()
    assert quick.internet.messages == [] and quick.internet.count('api.clair.im') == 1


def test_flipkart_products_are_watched_like_the_others(world):
    code = 'itmfb2d6b6ac46c9'
    link = f'https://www.flipkart.com/hi/oneplus-nord-buds/p/{code}?pid=ACCHH98VEHBAHRYH&lid=x'
    assert 'copy the address' in world.add(product='https://dl.flipkart.com/s/abcDEF').json()['detail']
    for wrong in ('https://www.flipkart.com/oneplus/p/itme', f'https://flipkart.com.evil.example/x/p/{code}', f'https://evil.example/www.flipkart.com/x/p/{code}'):
        assert world.add(product=wrong).status_code == 422, wrong
    world.link()
    mine = world.add(product='Look: ' + link, target='950').json()
    asin, address = code + '-ACCHH98VEHBAHRYH', f'https://www.flipkart.com/product/p/{code}?pid=ACCHH98VEHBAHRYH'
    assert (mine['asin'], mine['url']) == (asin, address)
    assert world.add(product=f'https://dl.flipkart.com/dl/x/p/{code.upper()}'.replace('ITM', 'itm')).status_code == 409
    world.run(); world.run()
    assert world.internet.fuller_asked == 0 and world.call('GET', '/products').json()['items'][0]['price'] == '1000.00'
    world.internet.price = 940
    world.run()
    assert world.internet.messages[-1][1].endswith(address)
    alert = next(u for u in world.call('GET', '/updates').json() if u['kind'] == 'alert')
    assert alert['product_id'] == mine['id'] and alert['name'] == 'Flipkart product'


def test_each_flipkart_colour_or_size_is_its_own_product(world):
    link = 'https://www.flipkart.com/samsung-galaxy-m35/p/itm94360d23ec184'
    grey, blue = (f'itm94360d23ec184-{pid}' for pid in ('MOBH2ZAYYUN63FV7', 'MOBH2Z9ZNJKYDE4D'))
    assert world.add(product=link + '?pid=MOBH2Z9ZNJKYDE4D&cmpid=product.share.pp').json()['asin'] == blue
    assert world.add(product=link + '?lid=LSTMOB&amp;pid=MOBH2ZAYYUN63FV7').json()['asin'] == grey
    assert world.add(product=link).status_code == 409 and world.add(product=blue).status_code == 409
    assert world.add(1, product=link).json()['asin'] in (blue, grey)  # Joins one that is checked already.
    world.run()
    asked = {json.loads(r.content)[0]['url'].split('pid=')[1] for r in world.internet.requests if r.url.path.endswith('/scrape')}
    assert asked == {'MOBH2ZAYYUN63FV7', 'MOBH2Z9ZNJKYDE4D'}


def test_a_flipkart_link_without_a_colour_keeps_the_first_one_it_showed(world):
    world.link()
    code, first = 'itm44a79f0efcfdd', 'itm44a79f0efcfdd-ACCFIRSTONESHOWN'
    assert world.add(product=f'https://www.flipkart.com/tee/p/{code}', target='1000').json()['asin'] == code
    world.run()
    assert world.call('GET', '/products').json()['items'][0]['asin'] == first
    assert world.internet.messages[-1][1].endswith('?pid=ACCFIRSTONESHOWN')
    assert next(u for u in world.call('GET', '/updates').json() if u['kind'] == 'alert')['product_id']
    world.internet.variant = 'ACCANOTHERCOLOUR'
    world.run()
    assert world.call('GET', '/products').json()['items'][0]['asin'] == first
    # The first one shown is followed already: this one waits as it is instead of stopping the run.
    world.internet.variant = 'ACCFIRSTONESHOWN'
    with world.databases.application.begin() as c:
        c.execute(TrackerItem.__table__.insert().values(id=uuid4(), asin=code, failures=0, next_check_at=datetime.now(UTC)))
    assert world.run()['failed'] == 0


def test_updates_list_what_changed_for_this_person(world):
    world.internet.more = MORE
    world.add(0, target='900'); world.link(0)
    world.run()
    world.add(1)  # Joins later, so earlier changes are not theirs.
    assert world.call('GET', '/updates').json() == []
    world.internet.price = 890
    world.run()
    world.internet.stock = 'Currently unavailable.'
    world.run()
    world.internet.stock, world.internet.more = 'In stock', MORE | {'buybox_seller': 'Shop B'}
    world.run()
    mine = world.call('GET', '/updates').json()
    assert sorted(u['kind'] for u in mine) == ['alert', 'alert', 'back', 'price', 'seller', 'sold-out']
    assert [u['at'] for u in mine] == sorted((u['at'] for u in mine), reverse=True)
    price = next(u for u in mine if u['kind'] == 'price')
    assert (price['before'], price['after'], price['name']) == ('1000.00', '890.00', 'Test product')
    assert next(u for u in mine if u['kind'] == 'alert')['status'] == 'sent'
    assert not any(u['kind'] == 'alert' for u in world.call('GET', '/updates', 1).json())
    assert world.call('GET', '/updates', 2).json() == [] and world.client.get('/api/tracker/updates').status_code == 401


def test_two_servers_starting_together_check_once_and_alert_once(world, monkeypatch):
    world.add(target='1500')
    world.link()
    monkeypatch.setattr(hosted, 'http_client', lambda: httpx2.Client(transport=httpx2.MockTransport(world.internet)))
    monkeypatch.setattr(hosted, 'load_keys', lambda: KEYS)
    servers = [hosted.Runs(lambda: world.databases.application, True) for _ in range(2)]
    normal = providers.brightdata

    def slow(client, key, asin):  # The first server is still waiting for the price when the second one tries.
        for _ in range(500):
            if any(s.last['status'] == 'busy' for s in servers):
                return normal(client, key, asin)
            sleep(.01)
        raise AssertionError('The second server was not kept out')
    monkeypatch.setattr(providers, 'brightdata', slow)
    for server in servers:
        server.start()
    for _ in range(1000):
        if all(s.last['status'] != 'running' for s in servers):
            break
        sleep(.01)
    assert sorted(s.last['status'] for s in servers) == ['busy', 'done']
    assert world.internet.count('api.brightdata.com') == 1 and len(world.internet.messages) == 1


def test_two_runs_at_once_do_not_check_twice(world):
    world.add()
    with world.databases.application.connect() as other:
        from backend.app.tracker.checker import RUN_LOCK
        other.scalar(select(func.pg_advisory_lock(RUN_LOCK)))
        assert world.checker().run() is None
        other.scalar(select(func.pg_advisory_unlock(RUN_LOCK)))
    assert [world.checker().run()['due'] for _ in range(3)] == [1, 1, 0]  # A new product is looked at twice.


@pytest.mark.parametrize('before', ['20261224_0028','20261224_0029','20261224_0030','20261224_0031','20261224_0032', '20261223_0027', '20261101_0026'])
def test_downgrade_and_upgrade_only_touch_the_new_tables(databases, before):
    from alembic import command
    with databases.migration.connect() as c:
        transaction = c.begin()
        try:
            config = m.alembic_config(connection=c, target=databases.migration_target)
            command.downgrade(config, before)
            m.verify_schema(c, revision=before)
            command.upgrade(config, 'head')
            m.verify_schema(c)
        finally:
            transaction.rollback()
