"""The extra product details and the answers made from saved prices. Nothing leaves this PC."""
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

import pytest

from backend.app.tracker import details, insight

START = datetime(2026, 12, 1, 6, tzinfo=UTC)
PHOTO = 'https://m.media-amazon.com/images/I/a.jpg'


def test_details_are_cleaned_and_shortened():
    found = details.read({
        'images': [PHOTO, PHOTO, 'https://evil.example/a.jpg', 'https://m.media-amazon.com@evil.example/a.jpg', 7],
        'features': ['  𝗧𝘄𝗼\n words\x00 ', '', None, 'x' * 900],
        'product_details': [{'type': 'Colour', 'value': 'Black'}, {'type': 'Colour', 'value': 'Blue'}, {'type': 'ASIN', 'value': 'B0'},
                            {'type': 'Importer Contact Information', 'value': 'A street'}, 'odd', {'type': 'Empty', 'value': None}],
        'product_rating_object': {'one_star': 1, 'two_star': 0, 'three_star': 2, 'four_star': 3, 'five_star': 4},
        'bought_past_month': True, 'bs_rank': 0, 'root_bs_rank': 577, 'root_bs_category': 'Computers', 'number_of_sellers': 5,
        'variations': [{'name': 'White', 'asin': 'B0G2GKKDB7'}, {'name': 'Bad', 'asin': '../../x'}]})
    assert found['photos'] == [PHOTO] and found['features'] == ['Two words', 'x' * 600]
    assert found['specs'] == [['Colour', 'Black']] and found['stars'] == [1, 0, 2, 3, 4]
    assert found['rank'] == {'place': 577, 'name': 'Computers'} and found['sellers'] == 5 and 'bought' not in found
    assert found['options'] == [{'asin': 'B0G2GKKDB7', 'name': 'White'}]


@pytest.mark.parametrize('odd', [None, -5, 5.5, 'text', {}, [], [None], [[]], [{}], {'a': 1}, float('nan'), 10**30, '\ud800'])
def test_odd_details_are_left_out(odd):
    fields = ('images', 'features', 'product_details', 'product_rating_object', 'bought_past_month', 'bs_rank', 'bs_category',
              'buybox_seller', 'number_of_sellers', 'delivery', 'variations', 'brand', 'categories')
    found = details.read(dict.fromkeys(fields, odd))
    assert set(found) <= {'seller', 'brand'}  # Plain text is fine there.
    str(found).encode()


def test_lasting_details_survive_a_shorter_reply():
    old = {'specs': [['a', '1'], ['b', '2']], 'photos': [PHOTO], 'seller': 'Shop', 'bought': 50}
    assert details.merge(old, {'specs': [['a', '9']]}) == {'specs': old['specs'], 'photos': [PHOTO]}


TOPIC = {'topic': 'Sound', 'positive_mentions_count': 30, 'negative_mentions_count': 9, 'topic_description': 'Mostly liked.'}
FULLER = {'customers_say_topics': [TOPIC | {'topic': 'Rare', 'positive_mentions_count': 1, 'negative_mentions_count': 3}, TOPIC, 'odd'],
          'other_sellers_prices': [{'seller_name': 'B', 'price': 62133.5, 'condition': 'New', 'seller_rating': 2, 'num_of_ratings': 40},
                                   {'seller_name': 'A', 'price': 51599, 'condition': 'New', 'seller_rating': 4.5, 'num_of_ratings': 834},
                                   {'seller_name': 'C', 'price': 100, 'condition': 'Used'}],
          'reviews_count': 834, 'number_of_sellers': 1, 'is_frequently_returned_item_badge': True,
          'variations': [{'name': 'White', 'asin': 'B0G2GKKDB7', 'price': 1599, 'currency': 'INR'},
                         {'name': 'Red', 'asin': 'B0G2GKKDB8', 'price': None, 'currency': 'INR'}]}


def test_the_fuller_reply_adds_topics_shops_and_version_prices():
    found = details.read_fuller(FULLER)
    assert found['more'] == {'topics': [{'name': 'Sound', 'liked': 30, 'disliked': 9, 'about': 'Mostly liked.'}],
        'shops': [{'name': 'A', 'price': '51599.00', 'rating': None, 'ratings': None},  # Those ratings are the product's.
                  {'name': 'B', 'price': '62133.50', 'rating': 2, 'ratings': 40}],
        'versions': [{'asin': 'B0G2GKKDB7', 'price': '1599.00'}], 'returned': True}
    assert found['sellers'] == 2 and len(found['options']) == 2
    kept = details.merge(found, {'photos': [PHOTO]})
    assert kept['more'] == found['more']
    newer = details.merge(found, details.read_fuller({}))['more']
    assert newer['topics'] == found['more']['topics'] and newer['shops'] == [] and newer['returned'] is False


@pytest.mark.parametrize('odd', [None, -5, 'text', {}, [None], [[]], [{}], {'a': 1}, float('nan'), 10**30])
def test_odd_fuller_parts_are_left_out(odd):
    inner = [{'topic': odd, 'positive_mentions_count': odd, 'negative_mentions_count': odd, 'seller_name': 'A', 'price': odd,
              'condition': 'New', 'seller_rating': odd, 'num_of_ratings': odd, 'name': 'White', 'asin': 'B0G2GKKDB7', 'currency': 'INR'}]
    for value in (odd, inner):
        found = details.read_fuller(dict.fromkeys(FULLER, value))
        assert found['more'] == {'topics': [], 'shops': [], 'versions': [], 'returned': False}


def test_a_target_is_suggested_only_from_prices_it_really_had():
    def suggest(prices, now):
        found = judge(prices, now)
        return found['target'] and str(found['target']), found['target_days']
    assert suggest([100] * 13, 100) == (None, None)  # Too few days to say.
    assert suggest([100] * 15 + [80] * 5, 100) == ('80', 5)
    assert suggest([100] * 19 + [50], 100) == (None, None)  # One day does not count.
    assert suggest([100] * 18 + [50, 85], 100) == ('85', 2)
    assert suggest([100] * 15 + [80] * 5, 81) == (None, None)  # Already there.
    assert suggest([100] * 15 + [80] * 5, None) == (None, None)


def judge(prices, now, *, available=True, list_price=None):
    rows = [(START + timedelta(days=n), price and D(price)) for n, price in enumerate(prices)]
    return insight.good_price(rows, price=now and D(now), available=available, list_price=list_price and D(list_price))


@pytest.mark.parametrize('now, kind', [('80', 'lowest'), ('95', 'low'), ('98', 'usual'), ('100', 'usual'), ('110', 'high')])
def test_good_price_compares_with_the_usual_price(now, kind):
    result = judge(['100'] * 12 + ['90' if now != '80' else '100', now], now)
    assert (result['kind'], result['usual'], result['days']) == (kind, D('100.00'), 14)


def test_good_price_says_when_it_is_too_early():
    result = judge(['100'] * 13, '100', list_price='150')
    assert result['kind'] == 'early' and result['usual'] is None and result['list_price_seen'] is None
    assert judge([], None)['kind'] == 'none' and judge(['100'] * 20, '100', available=False)['kind'] == 'none'
    assert insight.good_price([(START + timedelta(hours=n), D(9)) for n in range(12)], price=D(9), available=True, list_price=None)['days'] == 1


def test_crossed_out_price_is_checked_against_our_own_prices():
    assert judge(['100'] * 14, '100', list_price='150')['list_price_seen'] is False
    assert judge(['150'] + ['100'] * 14, '100', list_price='150')['list_price_seen'] is True


def test_changes_are_found_only_after_the_person_joined():
    rows = [(START + timedelta(hours=n), p and D(p), p is not None) for n, p in enumerate(['10', '9', '9', None, None, '9', '8'])]
    assert [c['kind'] for c in insight.price_changes(rows, START)] == ['price', 'sold-out', 'back', 'price']
    assert [c['kind'] for c in insight.price_changes(rows, START + timedelta(hours=4))] == ['back', 'price']
    sellers = [(START + timedelta(hours=n), s) for n, s in enumerate(['A', None, 'A', 'B'])]
    assert [(c['seller_before'], c['seller']) for c in insight.seller_changes(sellers, START)] == [('A', 'B')]
