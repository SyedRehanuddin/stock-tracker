"""What the bot says, without a database or Telegram."""
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D
from io import BytesIO
from types import SimpleNamespace
from uuid import uuid4

from PIL import Image
import pytest

from backend.app.auth.service import AuthFailure
from backend.app.tracker import cards, chart
from backend.app.tracker.bot import amount
from backend.app.tracker.routes import product_code

NOW = datetime(2026, 12, 24, 0, 5, tzinfo=UTC)


def product(**more):
    return SimpleNamespace(**{'id': uuid4(), 'asin': 'B0TESTAAA1', 'url': 'https://www.amazon.in/dp/B0TESTAAA1', 'name': 'Buds 4 Pro | 55dB',
        'image_url': None, 'price': D('4599'), 'list_price': None, 'available': True, 'rating': None, 'checked_at': NOW, 'failed_checks': 0,
        'lowest': D('4599'), 'highest': D('4599'), 'pin': None, 'target': D('4099'), 'paused': False} | more)


def test_amounts_are_written_the_indian_way():
    assert [cards.inr(D(v)) for v in ('5', '999', '1000', '4599.5', '150000', '12345678.90')] == [
        '₹5', '₹999', '₹1,000', '₹4,599.50', '₹1,50,000', '₹1,23,45,678.90']
    assert cards.moment(NOW) == '24 Dec, 5:35 AM'


@pytest.mark.parametrize('typed, read', [('3999', '3999'), ('₹3,999', '3999'), ('Rs. 1,49,999.50', '149999.50'), ('3999/-', '3999'),
    ('cheap', None), ('', None), ('-5', None), ('39 99', None), ('1.234', None)])
def test_amounts_people_type(typed, read):
    assert amount(typed) == read


@pytest.mark.parametrize('text', ['B0TESTAAA1', ' b0testaaa1 ', 'https://www.amazon.in/dp/B0TESTAAA1',
    'https://www.amazon.in/OnePlus-Buds/dp/B0TESTAAA1/ref=sr_1_1?crid=2&keywords=buds%20pro&th=1&psc=1', 'amazon.in/gp/product/B0TESTAAA1?x=1',
    'Buds 4 Pro https://m.amazon.in/gp/aw/d/B0TESTAAA1/?social_share=cm_sw. Bye', 'https://www.amazon.in/%E0%A4%AC/dp/B0TESTAAA1'])
def test_a_product_is_found_in_any_of_its_links(text):
    assert product_code(text) == 'B0TESTAAA1'


@pytest.mark.parametrize('text', ['https://www.amazon.com/dp/B0TESTAAA1', 'https://evil.example/amazon.in/dp/B0TESTAAA1', 'https://xamazon.in/dp/B0TESTAAA1',
    'https://www.amazon.in/s?k=buds', 'https://www.amazon.in/dp/B0TESTAAA12', 'hello', ''])
def test_other_addresses_are_not_products(text):
    with pytest.raises(AuthFailure):
        product_code(text)


@pytest.mark.parametrize('more, words', [({}, 'Not yet.'), ({'price': D('4200')}, 'Almost.'), ({'price': D('4099')}, 'Buy it.'), ({'target': None}, 'Your call.'),
    ({'available': False}, 'Sold out.'), ({'checked_at': None, 'price': None, 'lowest': None, 'highest': None}, 'Checking.')])
def test_every_state_has_the_websites_answer_and_a_card(more, words):
    p = product(**more)
    assert f'<b>{words}</b>' in cards.product(p).text and words in cards.products([p], 5, 'https://x').text
    cards.target(p), cards.pin(p), cards.remove(p)


def test_a_question_carries_its_product():
    text = cards.ask(product(), 'pin').text
    assert cards.asked({'entities': [{'url': text.split('"')[1]}]}) == ('B0TESTAAA1', 'pin')
    assert cards.asked({'entities': [{'url': 'https://evil.example/#pin'}, {}]}) is None and cards.asked(None) is None


def points(*prices):
    return [SimpleNamespace(checked_at=NOW + timedelta(hours=6 * n), price=None if p is None else D(p)) for n, p in enumerate(prices)]


def test_a_chart_needs_two_checks_and_one_price():
    assert chart.draw(product(), points(5)) is None and chart.draw(product(), points(None, None)) is None
    for prices in ((4999, 4599), (None, 5, None, 5), ('0.01', 99999999), (500,) * 1500):
        image = Image.open(BytesIO(chart.draw(product(name='बड्स Buds'), points(*prices))))
        assert image.size == (1200, 1000) and image.format == 'PNG'
