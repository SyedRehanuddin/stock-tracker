"""What the bot says, without a database or Telegram."""
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D
from io import BytesIO
from types import SimpleNamespace
from uuid import uuid4

import httpx2
from PIL import Image
import pytest

from backend.app.auth.service import AuthFailure
from backend.app.tracker import cards, chart, checker, telegram
from backend.app.tracker.bot import amount
from backend.app.tracker.routes import product_code

NOW = datetime(2026, 12, 24, 0, 5, tzinfo=UTC)


def product(**more):
    return SimpleNamespace(**{'id': uuid4(), 'shops': [], 'asin': 'B0TESTAAA1', 'url': 'https://www.amazon.in/dp/B0TESTAAA1', 'name': 'Buds 4 Pro | 55dB',
        'image_url': None, 'price': D('4599'), 'list_price': None, 'available': True, 'rating': None, 'checked_at': NOW, 'failed_checks': 0,
        'lowest': D('4599'), 'highest': D('4599'), 'pin': None, 'target': D('4099'), 'paused': False, 'wrong_link': False} | more)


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
    'Buds 4 Pro https://m.amazon.in/gp/aw/d/B0TESTAAA1/?social_share=cm_sw. Bye', 'https://www.amazon.in/%E0%A4%AC/dp/B0TESTAAA1',
    'https://www.amazon.in/clp/B0TESTAAA1?lv=shuf&dplnk=Y&ref=cm_sw_r_cso_cp_apan_clp_X1'])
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
    assert f'<b>{words}</b>' in cards.product(p).text and words in cards.products([p], 5).text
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


@pytest.mark.parametrize('family', [chart.READ, chart.POSTER])
def test_the_fonts_have_every_sign_the_pictures_need(family):
    pen = chart.Pen(Image.new('RGB', (9, 9)))
    for file, signs in (('latin', 'Az09,.:%–—’‘“”é'), ('latin-ext', '₹')):
        font = pen.font(file, 40, 900, family)
        assert all(bytes(font.getmask(c)) != bytes(font.getmask('\uffff')) for c in signs)


def pressed(card):
    return [b['text'] for row in card.buttons for b in row]


def good(**more):
    return SimpleNamespace(seller=None, source='', good_price=SimpleNamespace(**{'kind': 'low', 'days': 60, 'usual': D('4799'), 'lowest': D('4299'), 'highest': D('4999'),
        'list_price_seen': True, 'target': D('4299'), 'target_days': 6} | more))


def test_a_product_without_a_target_offers_prices_at_once():
    card = cards.product(product(target=None), good())
    assert pressed(card)[:2] == ['₹4,299, worth waiting for', '₹4,130, 10% less']  # 5% less is too much like the first.
    assert 'on 6 of 60 days' in card.text and 'What do you want to pay?' in card.text
    assert pressed(cards.product(product(target=None)))[:2] == ['₹4,360, 5% less', '₹4,130, 10% less']
    assert 'worth waiting for' not in cards.target(product(target=D('4299')), good()).text
    assert len(cards.product(product(), good()).buttons) == 4
    assert 'What do you want to pay?' not in cards.product(product(target=None, available=False), good()).text


def test_the_shops_crossed_out_price_is_not_shown():
    assert '9,999' not in cards.product(product(list_price=D('9999')), good()).text


def test_targets_far_below_every_price_are_not_offered():
    assert '20% less' not in str(pressed(cards.target(product(), good()))) and '20% less' in str(pressed(cards.target(product())))


def test_a_list_names_each_product_once_with_its_number():
    items = [product(name=f'Apple iPhone 17 256GB Storage Smartphone | 5G ({colour})', price=price) for colour, price in (('Black', D('4000')), ('Mist Blue', D('4599')))]
    card = cards.products(items, 5)
    assert '<b>1. Apple iPhone 17 256GB Storage Smartphone, Black</b>' in card.text and '<b>2. Apple iPhone 17 256GB Storage Smartphone, Mist Blue</b>' in card.text
    assert [(b['text'], b['style']) for b in card.buttons[0]] == [('1', 'success'), ('2', 'primary')]  # Green: buy it today.
    assert pressed(cards.products(items[:1], 5))[0] == 'Open it' and [len(row) for row in cards.products(items * 6, 20).buttons[:3]] == [5, 5, 2]
    assert cards.short_name('Buds (Pack of 2, Black)', 'B0TESTAAA1') == 'Buds'


def test_what_just_happened_is_said_first_and_leaves_no_gap():
    assert cards.product(product(), None, 'Target saved: ₹4,099.').text.startswith('<i>Target saved: ₹4,099.</i>\n\n<b>Buds 4 Pro</b>')
    for more in ({}, {'checked_at': None, 'price': None, 'failed_checks': 1}, {'available': False, 'paused': True}):
        assert '\n\n\n' not in cards.product(product(**more), None, 'x').text
    assert 'No price yet.' in cards.product(product(checked_at=None, price=None, failed_checks=1)).text
    assert 'Wrong link.' in cards.product(product(checked_at=None, price=None, failed_checks=1, wrong_link=True)).text
    assert 'You get a message' not in cards.product(product(available=False, paused=True)).text


def test_an_alert_compares_with_the_target_and_the_other_shop():
    def said(price, *more, lowest=None, reason='Back in stock'):
        text = checker.alert_text(reason, 'B0TESTAAA1', 'Buds', D(price), D('4100'), '700001', False, more)
        return cards.alert(text, SimpleNamespace(id=uuid4()), product(), lowest, None).text
    assert '₹99.50 above your target of ₹4,100' in said('4199.50') and 'Exactly at your target of ₹4,100' in said('4100')
    assert said('4000').startswith('🟢') and '₹100 below your target' in said('4000') and not said('4200').startswith('🟢')
    assert 'On Flipkart: ₹4,250, ₹250 more' in said('4000', 'On Flipkart: ₹4,250.00')
    assert 'On Flipkart: ₹3,900, but not for your PIN code' in said('4000', 'On Flipkart: ₹3,900.00, but not for your PIN code')
    assert 'Not confirmed for PIN 700001.' in said('4000') and 'the lowest price so far' in said('4000', lowest=D('4000')) and 'Lowest so far: ₹3,900' in said('4000', lowest=D('3900'))
    unknown = cards.alert(checker.alert_text('Price dropped', 'B0TESTAAA1', 'Buds | Black', D('90'), None, None, False), None, None, None, None)
    assert unknown.text.startswith('<b>The price dropped: ₹90</b>\nBuds') and 'https' not in unknown.text and unknown.photo is None


def test_the_weekly_summary_starts_with_what_there_is_to_buy():
    text = 'Your week\n2 products\n\nBuds\n₹90, no change this week. {}\n\nMouse\n₹80, no change this week. ₹5 above your target.'
    assert cards.week(text.format('At your target.'), None).text.startswith('<b>Your week: one to buy</b>\n\n🟢 <b>Buds</b>')
    assert cards.week(text.format('₹1 above your target.'), None).text.startswith('<b>Your week: nothing to buy yet</b>')


def test_the_list_starts_with_what_is_closest_to_buying():
    kinds = [product(available=False), product(target=None), product(), product(price=D('4000'))]
    assert sorted(kinds, key=cards.closeness) == kinds[::-1]
    assert 'All 5 places are used' in cards.products(kinds + kinds[:1], 5).text


@pytest.mark.parametrize('before, after, words', [({}, {}, 'still the same'), ({'price': D('4799')}, {}, '₹200 less than at the last check.'),
    ({'available': False}, {}, 'back in stock'), ({}, {'available': False}, 'It sold out'), ({'checked_at': None, 'price': None}, {}, 'two to four times a day')])
def test_a_check_says_what_it_found(before, after, words):
    assert words in cards.checked(product(**before), product(**after))


def purchase(**more):
    return product(**{'paid': D('4599'), 'usual': D('4799'), 'bought_at': NOW, 'follow_until': NOW + timedelta(days=10), 'days': 60} | more)


def test_purchases_say_how_good_the_price_was():
    assert 'You paid ₹4,599.' in cards.was_bought(purchase(), 'https://x').text and '3 January' in cards.was_bought(purchase(), 'https://x').text
    assert 'cheaper' not in cards.was_bought(purchase(follow_until=None), 'https://x').text
    assert [cards.on_the_day(purchase(**m)) for m in ({}, {'paid': D('4799')}, {'paid': D('5000')}, {'usual': None, 'highest': D('4999')}, {'usual': None})] == [
        '₹200 less than its usual price', 'Its usual price', '₹201 more than its usual price', '₹400 below the highest price I saw', None]
    many = cards.purchases([purchase(name='A very long name ' * 9, price=D('4000'))] * 100, 'https://x').text
    assert 'You saved ₹20,000.' in many and 'The other 90 are on the website' in many and len(many) < 4096
    assert 'You saved' not in cards.purchases([purchase(paid=D('9999'))], 'https://x').text


def test_an_alert_about_something_bought_has_its_photo_and_no_dead_buttons():
    message = 'Cheaper than you paid\nBuds 4 Pro | 55dB\nPrice: ₹4,099.00\nYou paid: ₹4,599.00\nIf you can still return it.\nhttps://www.amazon.in/dp/B0TESTAAA1'
    card = cards.alert(message, None, product(image_url='https://m.media-amazon.com/images/I/a.jpg'), D('4099'), None)
    assert card.text.startswith('<b>Cheaper than you paid: ₹4,099</b>\nBuds 4 Pro\n') and card.photo
    assert pressed(card) == ['Open on Amazon', 'Bought']


@pytest.mark.parametrize('reason, headline', [('At or below your target price', 'Buy it'), ('Back in stock', 'Back in stock'),
    ('Price dropped', 'The price dropped'), ('Cheaper than you paid', 'Cheaper than you paid'),
    ('Lowest price so far', 'Lowest price so far')])
def test_the_price_joins_the_headline_only_in_the_chat(reason, headline):
    """The Updates page reads the saved text, whose first line must stay the bare reason."""
    saved = checker.alert_text(reason, 'B0TESTAAA1', 'Buds 4 Pro', D('4099'), D('4100'), None, False)
    assert saved.split('\n')[:3] == [reason, 'Buds 4 Pro', 'Price: ₹4,099.00']
    first = cards.alert(saved, SimpleNamespace(id=uuid4()), product(), None, None).text.split('\n')[0]
    assert f'<b>{headline}: ₹4,099</b>' in first


def test_a_flipkart_photo_gets_a_wide_white_page():
    def served(content):
        return httpx2.Client(transport=httpx2.MockTransport(lambda _: httpx2.Response(200, content=content)))
    out = BytesIO()
    Image.new('RGB', (416, 416), 'red').save(out, 'JPEG')
    address = 'https://rukminim2.flixcart.com/image/a.jpeg'
    with served(out.getvalue()) as client, served(b'no picture') as broken:
        page = Image.open(BytesIO(telegram.wide(client, address)))
        assert page.size == (800, 360) and page.getpixel((10, 180)) == (255, 255, 255) and page.getpixel((400, 180))[0] > 240 > page.getpixel((400, 180))[1]
        assert telegram.wide(broken, address) == address
        for same in (None, b'png', 'https://m.media-amazon.com/images/I/a.jpg'):
            assert telegram.wide(client, same) is same
