"""The rules for one product at two shops, without a database."""
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from backend.app.tracker import cards, compare, details, shops
from backend.app.tracker.checker import decide_between

NOW = datetime(2026, 12, 25, 6, tzinfo=UTC)
AMAZON, FLIPKART = 'B0TESTAAA1', 'itm1234567890abc-ACCAAAABBBBCCCC1'


def item(price, available=True, hours=1, **more):
    return SimpleNamespace(**{'price': price and D(price), 'available': available, 'checked_at': NOW - timedelta(hours=hours), 'asin': AMAZON,
                              'name': None} | more)


@pytest.mark.parametrize('first,second,better', [
    (item(100), item(90), 1), (item(90), item(100), 0), (item(90), item(90), 0),
    (item(100), item(90, False), 0), (item(90, False), item(100), 1),              # Sold out is never the cheaper one.
    (item(100), item(90, hours=40), 0), (item(100, hours=40), item(90, hours=50), 1),  # Nor an old price, unless both are old.
    (item(90, False, 5), item(80, False, 1), 1), (item(None, None) , item(80, False), 0),
])
def test_the_shop_to_buy_from(first, second, better):
    assert compare.best([first, second], NOW) is (first, second)[better]


def test_a_shop_that_was_never_read_does_not_answer_for_the_other():
    unread = item(None, None)
    unread.checked_at = None
    sold_out = item(80, False)
    assert compare.best([unread, sold_out], NOW) is sold_out


def test_two_histories_become_the_best_price_of_each_moment():
    at = [NOW + timedelta(hours=n) for n in range(6)]
    amazon = [(at[0], 100), (at[2], 80), (at[4], None)]
    flipkart = [(at[1], 90), (at[3], 95), (at[5], None)]
    assert [price for _, price in compare.together(amazon, flipkart)] == [100, 90, 80, 80, 95, None]
    assert compare.together(amazon, []) == amazon


def said(**given):
    base = {'was_available': True, 'old_price': D(100), 'here': D(100), 'there': D(100), 'alerted_price': None, 'target': None}
    found = decide_between(**base | {name: D(value) if type(value) is int else value for name, value in given.items()})
    return found.reason, found.alerted_price


def test_only_a_better_price_than_both_is_news():
    assert said(here=90) == ('Price dropped', None)
    assert said(here=95, there=90)[0] is None  # Dropped here, still cheaper there.
    assert said(here=90, there=90)[0] is None  # Nothing got better.
    assert said(here=120, there=100)[0] is None


def test_a_target_is_told_once_for_both_shops():
    assert said(target=95, here=90) == ('At or below your target price', D(90))
    assert said(target=95, here=92, there=110, alerted_price=90) == (None, D(90))
    assert said(target=95, here=85, there=90, alerted_price=90) == ('At or below your target price', D(85))
    assert said(target=95, here=94, there=90) == (None, None)  # Its own check tells about the other one.
    assert said(target=95, here=110, there=90, alerted_price=88) == (None, D(88))  # Still at the target, over there.
    assert said(target=95, here=110, there=100, alerted_price=88) == (None, None)  # Above it at both: next time is news.
    assert said(target=95, here=90, there=90)[0] == 'At or below your target price'  # The same at both is told by one of them.


def test_back_in_stock_means_at_any_shop():
    assert said(was_available=False, here=100, there=None)[0] == 'Back in stock'
    assert said(was_available=False, here=120, there=100)[0] is None
    assert said(was_available=False, here=90, there=100)[0] == 'Price dropped'
    assert said(was_available=False, here=None, there=None, alerted_price=90) == (None, D(90))
    assert said(was_available=None, old_price=None, here=100, there=None)[0] is None  # The very first check


SAMSUNG = 'Samsung Galaxy M35 5G (Thunder Grey, 256 GB) (8 GB RAM)'


@pytest.mark.parametrize('here,there,words', [
    ('Samsung Galaxy M35 5G (Thunder Grey,8GB RAM,256GB Storage) | Expandable up to 1TB | 25W', SAMSUNG, []),
    ('Samsung Galaxy M35 5G (Thunder Grey,8GB RAM,128GB Storage)', SAMSUNG, ['Amazon says 128 GB, Flipkart says 256 GB.']),
    ('Olive oil 1 L', 'Olive oil (1000 ml)', []), ('Olive oil 1L', 'Olive oil 500 ml', ['Amazon says 1000 ml, Flipkart says 500 ml.']),
    ('Socks, Pack of 3', 'Socks (Pack of 6)', ['Amazon says pack of 3, Flipkart says pack of 6.']),
    ('EvoFox Katana S Mini | 1000Hz', 'EVOFOX Katana S Mini (Black)', []), (None, None, []),
])
def test_names_that_disagree(here, there, words):
    assert compare.doubts(item(100, name=here), item(100, name=there, asin=FLIPKART)) == words


def test_brands_and_prices_that_disagree():
    first, second = item(100, name='Vital shirt'), item(151, name='Shirt', asin=FLIPKART)
    found = compare.doubts(first, second, ('Vital', 'M Mart'))
    assert found == ['The brands are different: Vital and M Mart.', 'The prices are far apart, so one may be another version or another pack.']
    assert compare.doubts(first, item(150, name='VITAL shirt', asin=FLIPKART), ('Vital', 'Vital Clothing')) == []
    assert compare.doubts(first, item(None, name='x', asin=FLIPKART), (None, 'Vital')) == []


def test_the_colour_is_read_from_the_list_of_versions():
    reply = {'variant_id': 'B', 'variants': [{'sku': '1', 'variant_id': 'A'}, {'sku': '2', 'variant_id': 'B'}],
             'variants_attributes': [{'sku_variant_option': n, 'attributes_dict': [{'key': 'Color', 'value': name}]} for n, name in (('1', 'Camel'), ('2', 'Onion'))]}
    assert details.read_flipkart(reply)['chosen'] == [['Colour', 'Onion']]
    for wrong in ({'variant_id': 'C'}, {'variants': None}, {'variants': reply['variants'][:1]}, {'variants_attributes': [{}, {}]}, {'variant_id': None}):
        assert 'chosen' not in details.read_flipkart(reply | wrong)


def test_only_amazon_has_pin_checks_today():
    assert shops.pin_checked(AMAZON) and not shops.pin_checked(FLIPKART)


def test_a_message_names_the_shop_only_when_there_are_two():
    link = shops.url(FLIPKART)
    single = cards.read_alert(f'Price dropped\nBuds\nPrice: ₹90.00\n{link}')
    double = cards.read_alert(f'Price dropped\nBuds\nPrice: ₹90.00\nOn Amazon: ₹1,100.00\n{link}')
    gone = cards.read_alert(f'Price dropped\nBuds\nPrice: ₹90.00\nOn Amazon: sold out\n{link}')
    assert [cards.place_of(found, address) for _, _, found, address in (single, double, gone)] == ['', ' at Flipkart', ' at Flipkart']
    assert double[2] == [('Price', '₹90'), ('On Amazon', '₹1,100')] and gone[2][1] == ('On Amazon: sold out', None)
