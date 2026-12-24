"""The words, tags and preview picture of a public page, without a database."""
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D
from io import BytesIO
import re

from PIL import Image
import pytest

from backend.app.tracker import poster, sharing
from backend.app.tracker.routes import Details, GoodPrice, PricePoint

NOW = datetime(2026, 12, 24, 12, tzinfo=UTC)


def found(prices=(4999, 4599), *, name='OnePlus Nord Buds 4 Pro', kind='low', available=True, checked=True):
    known = [D(p) for p in prices if p is not None]
    return sharing.Shared(
        product=sharing.SharedProduct(asin='B0GQTSHLLR', name=name, image_url=None, price=known[-1] if known else None,
            list_price=None, available=available if checked else None, rating=None, ratings_count=None,
            checked_at=NOW if checked else None, lowest=min(known, default=None), highest=max(known, default=None)),
        points=[PricePoint(checked_at=NOW - timedelta(hours=6 * (len(prices) - n)), price=p, available=p is not None) for n, p in enumerate(prices)],
        details=Details(good_price=GoodPrice(kind=kind, days=20, days_needed=14, usual=None, lowest=None, highest=None, list_price_seen=None)))


def draw(it):
    return poster.draw(it.product.name or '', sharing.headline(it.product), *sharing.verdict(it.product, it.details.good_price),
                       it.product.checked_at, tuple((p.checked_at, p.price) for p in it.points))


def test_the_tags_say_the_price_and_its_day():
    head = sharing.tags(found(), 'https://example.com/p/x')
    assert '<title>OnePlus Nord Buds 4 Pro: ₹4,599 on 24 Dec | Stock Tracker</title>' in head
    assert 'Less than it usually costs. Between ₹4,599 and ₹4,999 so far.' in head
    assert f'content="https://example.com/p/x.png?v={int(NOW.timestamp())}"' in head and 'noindex' in head


def test_a_name_cannot_leave_its_tag():
    head = sharing.tags(found(name='"><script>alert(1)</script>\\1 & <b>'), 'https://example.com/p/x')
    assert '<script' not in head and '<b>' not in head and '&quot;&gt;' in head
    assert set(re.findall(r'<(/?\w+)', head)) == {'title', '/title', 'meta'}


@pytest.mark.parametrize('it, tone, words', [
    (found(kind='lowest'), 'buy', '₹4,599'), (found(kind='high'), 'wait', '₹4,599'), (found(kind='early'), 'none', '₹4,599'),
    (found((4999, None), available=False, kind='none'), 'none', 'Sold out'), (found((), checked=False, kind='none'), 'none', 'No price yet')])
def test_colour_and_headline(it, tone, words):
    assert sharing.verdict(it.product, it.details.good_price)[0] == tone and sharing.headline(it.product) == words


@pytest.mark.parametrize('it', [found(), found(()), found((None, None), available=False), found((9,)), found((100, 100, 100)),
    found((None, 1299999.5, None, 12999999.99)), found([100 + n % 7 for n in range(1500)]), found(name='मोबाइल फ़ोन 手机'),
    found(name='W' * 300), found(name=None), found((), checked=False)])
def test_every_product_gets_a_picture_with_nothing_over_the_edge(it):
    png = draw(it)
    image = Image.open(BytesIO(png)).convert('RGB')
    assert image.size == (1200, 630) and len(png) < 300_000  # WhatsApp skips large ones.
    back = image.getpixel((1199, 0))
    assert all(image.getpixel((1190, y)) == back for y in range(630)) and all(image.getpixel((x, 5)) == back for x in range(1200))


def test_codes_cannot_be_guessed_and_survive_a_chat():
    assert sharing.LENGTH == 22 and len(set(sharing.LETTERS)) == 62 and sharing.LETTERS.isalnum()
