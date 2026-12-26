"""One product at Amazon and Flipkart: finding, joining, checking, alerts, buying and leaving."""
from datetime import timedelta
from threading import Barrier

import pytest
from sqlalchemy import func, select, update

from backend.app.database.base import utc_now
from backend.app.tracker import limits, shops, showcase
from backend.app.tracker.checker import Checker
from backend.app.tracker.models import TrackerItem, TrackerShare, TrackerUsage, TrackerWatch
from backend.tests.integration.test_telegram_bot_postgresql import chat, connect, items, world_run  # noqa: F401
from backend.tests.integration.test_tracker_postgresql import ASIN, OTHER, PIN, world  # noqa: F401

pytestmark = pytest.mark.db_integration
SHIRT = 'itm1234567890abc'
PINK, BLUE = SHIRT + '-TSHPINKPINKPINK1', SHIRT + '-TSHBLUEBLUEBLUE1'
AT_FLIPKART, BLUE_THERE = shops.url(PINK).rsplit('/', 1)[1], shops.url(BLUE).rsplit('/', 1)[1]


def start(world, amazon=1000, flipkart=900, **options):  # noqa: F811
    """Follow it at Amazon, then join Flipkart. Returns the path of the product."""
    world.internet.prices |= {ASIN: amazon, AT_FLIPKART: flipkart}
    path = '/products/' + world.add(**options).json()['id']
    world.run()
    world.internet.messages.clear()
    assert world.call('POST', path + '/shops/find', json={'product': shops.url(PINK)}).status_code == 200
    joined = world.call('POST', path + '/shops', json={'asin': PINK})
    assert joined.status_code == 200, joined.text
    return path


def now(world):  # noqa: F811
    return world.call('GET', '/products').json()['items'][0]


def test_the_second_shop_is_shown_first_and_joined_only_after_a_yes(world):  # noqa: F811
    world.internet.prices |= {ASIN: 1000, AT_FLIPKART: 900}
    world.internet.names |= {ASIN: 'Phone (128 GB)', AT_FLIPKART.partition('?')[0]: 'Phone (256 GB)'}
    world.internet.flipkart_more = {'variants': [{'sku': 'x', 'variant_id': PINK[-16:]}],
        'variants_attributes': [{'sku_variant_option': 'x', 'attributes_dict': [{'key': 'Color', 'value': 'Pink'}]}]}
    path = '/products/' + world.add().json()['id']
    world.run()
    found = world.call('POST', path + '/shops/find', json={'product': 'Look! ' + shops.url(PINK)}).json()
    assert found['asin'] == PINK and found['price'] == '900.00' and found['name'] == 'Phone (256 GB)' and found['followed'] is False
    assert found['doubts'] == ['Amazon says 128 GB, Flipkart says 256 GB.'] and found['chosen'] == [['Colour', 'Pink']]
    assert now(world)['shops'] == [] and now(world)['price'] == '1000.00'
    asked = world.internet.count('api.brightdata.com')
    assert world.call('POST', path + '/shops/find', json={'product': PINK.replace('-', '?pid=').join(['https://www.flipkart.com/p/p/', ''])}).status_code == 200
    assert world.internet.count('api.brightdata.com') == asked  # Read a moment ago, so no check is spent.

    joined = world.call('POST', path + '/shops', json={'asin': PINK}).json()
    assert (joined['asin'], joined['price'], joined['name'], joined['lowest'], joined['highest']) == (PINK, '900.00', 'Phone (128 GB)', '900.00', '1000.00')
    assert [(one['asin'], one['price'], one['fresh']) for one in joined['shops']] == [(ASIN, '1000.00', True), (PINK, '900.00', True)]
    assert joined['shops'][1]['chosen'] == [['Colour', 'Pink']]
    both = world.call('GET', path + '/shops').json()
    assert [(line['asin'], [point['price'] for point in line['points']]) for line in both] == [(ASIN, ['1000.00']), (PINK, ['900.00'])]
    assert [point['price'] for point in world.call('GET', path + '/history').json()] == ['1000.00', '900.00']
    details = world.call('GET', path + '/details').json()
    assert details['source'] == ASIN and details['good_price']['lowest'] == '900.00'


def test_what_cannot_be_joined(world, monkeypatch):  # noqa: F811
    path = start(world)
    find = lambda link, at=path: world.call('POST', at + '/shops/find', json={'product': link})  # noqa: E731
    assert find(shops.url(BLUE)).status_code == 409  # It has both shops.
    other = '/products/' + world.add(product=OTHER).json()['id']
    assert find(ASIN, other).status_code == 422 and find('nothing', other).status_code == 422
    assert find(shops.url(PINK), other).json()['detail'] == 'You already compare that one with another product.'
    assert world.call('POST', other + '/shops', json={'asin': BLUE}).status_code == 404  # Never looked at.
    assert world.call('POST', other + '/shops', json={'asin': 'x'}).status_code == 422
    assert world.add(product=shops.url(PINK)).status_code == 409 and world.add().status_code == 409
    for method, end, body in (('POST', '/shops/find', {'product': shops.url(BLUE)}), ('POST', '/shops', {'asin': PINK}), ('GET', '/shops', None),
                              ('DELETE', '/shops/' + PINK, None)):
        assert world.call(method, path + end, 1, **({'json': body} if body else {})).status_code == 404  # Somebody else's product
    monkeypatch.setattr(limits, 'COMPARE_PER_DAY', 1)
    assert find(shops.url(BLUE), other).status_code == 429


def test_the_second_shop_costs_checks_but_no_place(world, monkeypatch):  # noqa: F811
    monkeypatch.setattr(limits, 'PRODUCTS_PER_USER', 2)
    path = start(world)
    assert world.run()['checked'] == 2
    assert world.add(product=OTHER).status_code == 201 and world.add(product='B0TESTAAA3').status_code == 409
    monkeypatch.setattr(limits, 'PRODUCTS_IN_TOTAL', 3)
    assert world.add(1, 'B0TESTAAA3').status_code == 409
    world.internet.requests.clear()
    assert world.call('POST', path + '/check').status_code == 200 and world.internet.count('api.brightdata.com') == 2
    assert world.scalar(select(TrackerUsage.used).where(TrackerUsage.name == f'check-now:all:{utc_now():%Y-%m-%d}')) == 3  # One was the lookup.


def test_joining_two_followed_products_makes_them_one(world):  # noqa: F811
    world.internet.prices |= {ASIN: 1000, AT_FLIPKART: 900}
    first, second = world.add().json()['id'], world.add(product=shops.url(PINK), target='850').json()['id']
    world.run()
    code = world.call('POST', f'/products/{second}/share').json()['share']
    assert world.call('POST', f'/products/{first}/shops/find', json={'product': shops.url(PINK)}).json()['followed'] is True
    joined = world.call('POST', f'/products/{first}/shops', json={'asin': PINK}).json()
    assert joined['target'] == '850.00' and joined['share'] == code
    assert world.scalar(select(func.count()).select_from(TrackerWatch)) == 1 and world.scalar(select(func.count()).select_from(TrackerShare)) == 1
    page = world.client.get('/api/tracker/shared/' + code).json()
    assert page['product']['asin'] == PINK and [one['asin'] for one in page['product']['shops']] == [ASIN, PINK]
    assert [line['asin'] for line in page['lines']] == [ASIN, PINK] and 'target' not in str(page['product'])


def test_one_target_for_both_shops_names_the_cheaper_one(world):  # noqa: F811
    world.link()
    start(world, target='950', flipkart=960)
    world.internet.prices[AT_FLIPKART] = 940
    world.run()
    (_, text), = world.internet.messages
    assert text.startswith('At or below your target price') and 'Price: ₹940.00' in text and 'On Amazon: ₹1,000.00' in text and shops.url(PINK) in text
    world.internet.prices[ASIN] = 945  # At the target too, but not better.
    world.run()
    assert len(world.internet.messages) == 1
    world.internet.prices[ASIN] = 930
    world.run()
    assert len(world.internet.messages) == 2 and 'On Flipkart: ₹940.00' in world.internet.messages[1][1] and shops.url(ASIN) in world.internet.messages[1][1]
    world.internet.prices[ASIN] = None  # Sold out there. Flipkart is still at the target, which is no news.
    world.run()
    product = now(world)
    assert len(world.internet.messages) == 2 and product['asin'] == PINK and product['price'] == '940.00' and product['available'] is True
    world.internet.prices[AT_FLIPKART] = None
    world.run()
    assert now(world)['available'] is False and len(world.internet.messages) == 2
    world.internet.prices[AT_FLIPKART] = 1100
    world.run()
    assert world.internet.messages[2][1].startswith('Back in stock') and 'On Amazon: sold out' in world.internet.messages[2][1]
    shown = world.call('GET', '/updates').json()
    assert {row['shop'] for row in shown} == {'Amazon', 'Flipkart'} and {row['name'] for row in shown} == {'Test product'}


def test_a_price_that_does_not_count_for_the_pin_leaves_the_other_shop(world):  # noqa: F811
    world.link()
    start(world, target='950', pin=PIN, flipkart=1000)
    world.internet.prices[ASIN], world.internet.pin_price = 900, 990
    world.run()
    assert world.internet.messages == [] and world.internet.count('api.clair.im') == 1
    world.internet.prices[AT_FLIPKART] = 940  # More than Amazon says, but Amazon's price is not for this PIN code.
    world.run()
    (_, text), = world.internet.messages
    assert shops.url(PINK) in text and 'On Amazon: ₹900.00, but not for your PIN code' in text and f'Confirmed for PIN {PIN}' in text
    world.run()
    assert len(world.internet.messages) == 1 and world.internet.count('api.clair.im') == 1  # Neither is asked nor told again.


def test_each_shop_remembers_its_own_refusal(world):  # noqa: F811
    world.link()
    path = start(world, target='950', pin=PIN, flipkart=1000)  # SerpApi gives the first look, and later looks at the PIN code.
    world.internet.prices[AT_FLIPKART], world.internet.delivered = 920, False
    world.run(); world.run()
    assert world.internet.messages == [] and world.internet.count('serpapi.com') == 2
    world.internet.prices[ASIN] = world.internet.pin_price = 940  # More than Flipkart asks, but Flipkart does not deliver here.
    world.run()
    (_, text), = world.internet.messages
    assert shops.url(ASIN) in text and 'On Flipkart: ₹920.00, but not for your PIN code' in text and f'Confirmed for PIN {PIN}' in text
    world.internet.prices[ASIN], world.internet.pin_price = 930, 990  # Now Amazon asks more here as well.
    world.run(); world.run()
    assert len(world.internet.messages) == 1 and (world.internet.count('serpapi.com'), world.internet.count('api.clair.im')) == (2, 2)
    assert world.call('PATCH', path, json={'pin': PIN}).status_code == 200  # A change by the person starts afresh.
    world.internet.delivered = True
    world.run()
    assert len(world.internet.messages) == 2 and shops.url(PINK) in world.internet.messages[1][1] and world.internet.count('serpapi.com') == 3


def test_the_first_real_check_of_a_second_shop_is_no_drop(world):  # noqa: F811
    """Its price came from the quick service and was on the page already."""
    world.link()
    start(world, amazon=1000, flipkart=900)
    assert world.internet.count('serpapi.com') == 1
    world.run()
    assert world.internet.messages == []
    world.internet.prices[AT_FLIPKART] = 850
    world.run()
    assert len(world.internet.messages) == 1 and '₹850.00' in world.internet.messages[0][1]


def test_an_old_price_is_not_called_the_cheaper_one(world):  # noqa: F811
    path = start(world)
    with world.databases.application.begin() as c:
        c.execute(update(TrackerItem).where(TrackerItem.asin == PINK).values(checked_at=utc_now() - timedelta(hours=40)))
    product = now(world)
    assert product['asin'] == ASIN and [one['fresh'] for one in product['shops']] == [True, False]
    world.internet.prices[AT_FLIPKART] = 800
    assert world.call('POST', path + '/check').json()['price'] == '800.00'


def test_either_shop_can_go_and_the_rest_stays(world):  # noqa: F811
    path = start(world, target='700', pin=PIN)
    code = world.call('POST', path + '/share').json()['share']
    left = world.call('DELETE', path + '/shops/' + ASIN).json()
    assert (left['asin'], left['shops'], left['target'], left['pin'], left['share']) == (PINK, [], '700.00', PIN, code)
    assert world.call('DELETE', path + '/shops/' + PINK).status_code == 404  # The last one goes with the product.
    assert world.call('POST', path + '/shops/find', json={'product': ASIN}).status_code == 200
    back = world.call('POST', path + '/shops', json={'asin': ASIN}).json()
    assert [one['asin'] for one in back['shops']] == [PINK, ASIN]
    assert world.call('PATCH', path, json={'pin': PIN}).status_code == 200
    assert world.call('DELETE', path).status_code == 204 and world.run()['due'] == 0


def test_the_purchase_is_kept_at_the_shop_where_it_was_bought(world):  # noqa: F811
    path = start(world)
    assert world.call('POST', path + '/bought', json={'paid': '1000', 'asin': OTHER}).status_code == 422
    bought = world.call('POST', path + '/bought', json={'paid': '1000', 'asin': ASIN}).json()
    assert bought['asin'] == ASIN and bought['lowest'] == '900.00' and world.run()['due'] == 1
    second = '/products/' + world.add(product=shops.url(PINK)).json()['id']
    assert world.call('POST', second + '/bought', json={'paid': '900'}).json()['asin'] == PINK


def test_the_demo_can_show_both_shops(world, monkeypatch):  # noqa: F811
    monkeypatch.setattr(showcase, 'PRODUCTS', (OTHER,))
    monkeypatch.setattr(showcase, 'ALSO_AT', {OTHER: PINK})
    monkeypatch.setattr(showcase, 'REMEMBER', 0)
    world.internet.prices |= {OTHER: 500, AT_FLIPKART: 450}
    assert world.run()['checked'] == 2
    (shown,) = world.client.get('/api/tracker/demo').json()
    assert shown['product']['asin'] == PINK and shown['product']['name'] == 'Test product' and len(shown['lines']) == 2


def test_the_chat_knows_both_shops(chat):  # noqa: F811
    connect(chat)
    chat.world.internet.prices |= {ASIN: 1000, AT_FLIPKART: 900}
    chat.write(ASIN)
    path = '/products/' + items(chat)[0]['id']
    chat.world.call('POST', path + '/shops/find', json={'product': shops.url(PINK)})
    chat.world.call('POST', path + '/shops', json={'asin': PINK})
    shown = chat.write('/list')['text']
    assert '<b>₹900</b> at Flipkart' in shown
    card = chat.write(shops.url(PINK))['text']
    assert '<b>₹900</b> at Flipkart' in card and 'On Amazon: ₹1,000, ₹100 more' in card and 'already' in card
    world_run(chat)
    assert chat.press('Price chart')['photo']
    chat.write(ASIN)
    offered = chat.press('I bought it')
    assert 'What did you pay' in offered['text']
    chat.press('Other, Amazon')
    assert 'You paid ₹980 at Amazon.' in chat.reply('980')['text']
    assert chat.world.call('GET', '/bought').json()[0]['asin'] == ASIN


def at_once(monkeypatch):
    """Both shops have decided before either of them saves."""
    together, person = Barrier(2, timeout=20), Checker._person

    def decide(self, *given):
        decided = person(self, *given)
        together.wait()
        return decided

    monkeypatch.setattr(Checker, '_person', decide)


@pytest.mark.parametrize('target,amazon,flipkart,most', [(None, 900, 900, 1), (None, 900, 850, 2), ('950', 900, 900, 1), ('950', 900, 850, 2)])
def test_both_shops_dropping_at_the_same_moment_is_told_once(world, monkeypatch, target, amazon, flipkart, most):  # noqa: F811
    world.link()
    start(world, amazon=1000, flipkart=1000, target=target)
    world.run()  # Before this, Bright Data has never read the second one.
    at_once(monkeypatch)
    world.internet.prices |= {ASIN: amazon, AT_FLIPKART: flipkart}
    assert world.run()['checked'] == 2
    told = [text for _, text in world.internet.messages]
    assert 1 <= len(told) <= most
    assert any(f'Price: ₹{min(amazon, flipkart)}.00' in text for text in told)
    assert world.run()['checked'] == 2 and len(world.internet.messages) == len(told)


@pytest.mark.parametrize('amazon,flipkart,sent_from', [(900, 850, ASIN), (850, 900, PINK)])
def test_a_cheaper_shop_that_does_not_count_here_hides_nothing_at_the_same_moment(world, monkeypatch, amazon, flipkart, sent_from):  # noqa: F811
    world.link()
    start(world, amazon=1000, flipkart=1000, target='950', pin=PIN)
    at_once(monkeypatch)
    world.internet.prices |= {ASIN: amazon, AT_FLIPKART: flipkart}
    world.internet.delivered, world.internet.pin_price = sent_from == PINK, 900 if sent_from == ASIN else 990
    assert world.run()['checked'] == 2
    (_, text), = world.internet.messages
    assert shops.url(sent_from) in text and 'Price: ₹900.00' in text and f'Confirmed for PIN {PIN}' in text
    assert world.run()['checked'] == 2 and len(world.internet.messages) == 1
