"""The rules behind the messages a person can turn on, without a database."""
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D
from types import SimpleNamespace as N

import pytest

from backend.app import mail
from backend.app.tracker import cards, choices, emails

NOW = datetime(2026, 12, 27, 5, 0, tzinfo=UTC)  # Sunday, 10:30 in the morning in India
ALL = N(lowest=True, big_drop=True, new_seller=True)


def days(*prices, step=1):
    """One price a day, the last one a day ago."""
    return [(NOW - timedelta(days=step * (len(prices) - n)), None if p is None else D(p)) for n, p in enumerate(prices)]


def test_the_lowest_price_needs_a_week_of_prices_and_says_how_many_days():
    assert choices.lowest_yet(days(*[100] * 6), D(90)) is None  # Six days say too little.
    assert choices.lowest_yet(days(*[100] * 7), D(90)) == 7
    assert choices.lowest_yet(days(*[100] * 7), D(100)) is None  # The same price again is not news.
    assert choices.lowest_yet(days(100, None, 100, 100, 100, 100, 100), D(90)) is None  # A sold-out day has no price.
    assert choices.lowest_yet([(NOW - timedelta(minutes=n), D(100)) for n in range(40)], D(90)) is None  # Many checks, one day.
    assert choices.lowest_yet([], D(90)) is None


@pytest.mark.parametrize(('before', 'price', 'found'), [
    ((100,), 90, 100), ((100,), 91, None), ((100, 95), 89, 100),       # Two small drops together count.
    ((100, 90), 90, None), ((100, 90), 85, None), ((100, 90), 80, 100),  # The next 10% is news again.
    ((100, 90, 95), 90, None), ((90, 100), 90, 100), ((), 50, None), ((None,), 50, None), ((100,), 120, None)])
def test_a_big_drop_is_told_once_for_every_ten_percent(before, price, found):
    assert choices.big_drop(days(*before), D(price), NOW) == found


def test_a_big_drop_looks_back_one_week():
    assert choices.big_drop([(NOW - timedelta(days=8), D(200)), (NOW - timedelta(days=1), D(100))], D(95), NOW) is None


def test_only_a_seller_never_seen_before_is_new():
    assert choices.seller_before(['Shop A', None, 'Shop B'], 'Shop C') == 'Shop B'
    for known, seller in ((['Shop A', 'Shop B'], 'shop a'), ([], 'Shop A'), ([None], 'Shop A'), (['Shop A'], None)):
        assert choices.seller_before(known, seller) is None


def test_one_check_gives_one_message_and_nothing_that_was_not_asked_for():
    facts = dict(price=D(80), seller='Shop B', rows=days(*[100] * 9), sellers=['Shop A'], now=NOW)
    every = choices.extra(ALL, **facts)
    assert every.reason == 'Lowest price so far'
    assert every.lines == ['In 9 days of checks it never cost less', 'Highest in the last 7 days: ₹100.00', 'Now sold by Shop B, before by Shop A']
    assert choices.extra(N(lowest=False, big_drop=True, new_seller=False), **facts).reason == 'Price down 20% this week'
    assert choices.extra(N(lowest=False, big_drop=False, new_seller=True), **facts).reason == 'New seller'
    assert choices.extra(N(lowest=False, big_drop=False, new_seller=False), **facts) is None


@pytest.mark.parametrize(('start', 'end', 'utc_hour', 'quiet'), [
    (22, 7, 17, True), (22, 7, 1, True), (22, 7, 2, False), (22, 7, 16, False),  # 22:30, 6:30, 7:30 and 21:30 in India
    (13, 15, 8, True), (13, 15, 10, False), (None, None, 20, False)])
def test_quiet_hours_are_india_hours_and_may_pass_midnight(start, end, utc_hour, quiet):
    assert choices.is_quiet(start, end, NOW.replace(hour=utc_hour)) is quiet


def test_the_summary_time_is_the_last_sunday_at_ten_in_india():
    sunday = datetime(2026, 12, 27, 4, 30, tzinfo=UTC)
    assert choices.last_summary_time(NOW) == sunday == choices.last_summary_time(sunday)
    assert choices.last_summary_time(sunday - timedelta(seconds=1)) == sunday - timedelta(days=7)
    assert choices.last_summary_time(sunday + timedelta(days=6)) == sunday


def item(price, available=True, checked=NOW):
    return N(price=price and D(price), available=available, checked_at=checked)


def test_the_summary_says_only_what_the_prices_show():
    week = days(*[100] * 6, 80, 95)[1:]
    assert choices.week_line(item(90), D(85), week, NOW) == '₹90, down ₹10 this week. It was ₹80 at its lowest. ₹5 above your target.'
    assert choices.week_line(item(100), None, days(100, 100), NOW) == '₹100, no change since Friday.'
    assert choices.week_line(item(120), D(120), days(100, 120), NOW) == '₹120, up ₹20 since Friday. At your target.'
    assert choices.week_line(item(90, False), D(95), days(90), NOW) == 'Sold out. The last price was ₹90.'
    assert choices.week_line(item(None, False), None, [], NOW) == 'Sold out.'
    late = choices.week_line(item(90, checked=NOW - timedelta(days=3)), D(95), [], NOW)
    assert late == '₹90. ₹5 below your target. Last checked 24 Dec, 10:30 AM.'


def test_the_seller_is_named_once_and_a_late_message_says_when_the_price_was_seen():
    message = ('New seller\nBuds\nPrice: ₹900.00\nNow sold by <b>B</b>, before by A\nhttps://www.amazon.in/dp/B0TESTAAA1')
    product, watch = N(name='Buds', asin='B0TESTAAA1', image_url=None), N(id=N(hex='a' * 32))
    card = cards.alert(message, watch, product, None, '<b>B</b>', late='This was the price on 26 Dec, 11:40 PM.')
    assert card.text.count('old by') == 1 and '&lt;b&gt;B&lt;/b&gt;' in card.text and '<b>B</b>' not in card.text
    assert card.text.endswith('<i>This was the price on 26 Dec, 11:40 PM.</i>')
    subject, content = emails.alert(message, watch, product, None, '<b>B</b>', N(origin='https://x.example'), 'code',
                                    late='This was the price on 26 Dec, 11:40 PM.')
    assert subject == 'New seller: Buds, ₹900' and content.count('old by') == 1 and '<b>B</b>' not in content and '11:40 PM' in content


def test_the_summary_is_dressed_up_for_the_chat_and_for_email():
    message = 'Your week\n2 products\n\nTom & Jerry\n₹90, down ₹10 this week.\n\nBuds\nSold out.'
    card = cards.alert(message, None, None, None, None, site='https://x.example')
    assert card.text == '<b>Your week: 2 products</b>\n\n<b>Tom &amp; Jerry</b>\n₹90, down ₹10 this week.\n\n<b>Buds</b>\nSold out.'
    subject, content = emails.alert(message, None, None, None, None, N(origin='https://x.example'), 'code')
    assert subject == 'Your week: 2 products' and 'Tom &amp; Jerry' in content and '/#/email/stop/code' in content
    assert cards.alert(message, None, None, None, None).buttons  # Also without the public address.


def mailed(first, *lines, watch=True):
    watched = N(id='1') if watch else None
    return emails.alert('\n'.join([first, 'Buds', 'Price: ₹1,000.00', *lines, 'https://www.amazon.in/dp/B0TESTAAA1']), watched, None, None, None, N(origin='https://x.example'), 'code')[1]


def test_an_email_has_the_colour_of_the_answer():
    colour = lambda html: next(name for name, value in mail.TONES.items() if f'bgcolor="{value}"' in html)
    assert colour(mailed('At or below your target price', 'Your target: ₹1,000.00')) == 'buy'
    assert colour(mailed('Back in stock', 'Your target: ₹960.00')) == 'near' and colour(mailed('Back in stock', 'Your target: ₹900.00')) == 'wait'
    assert colour(mailed('Price dropped')) == colour(mailed(cards.CHEAPER, 'You paid: ₹1,200.00', watch=False)) == 'buy'
    assert colour(mailed('New seller', 'Now sold by B, before by A')) == 'none'


def test_the_last_line_of_an_email_is_a_whole_sentence():
    assert '>Stop all alert emails</a>.' in mailed(cards.CHEAPER, watch=False) and ', or <a href="https://x.example/#/email/stop/code"' in mailed('Price dropped')


def test_an_email_needs_no_style_sheet_and_loads_only_the_logo():
    page = mail.page(mail.card('buy', '<b>', 'x & y', [mail.button('Go', 'https://x.example/?a="')]), 'https://x.example')
    assert '&lt;b&gt;' in page and 'x &amp; y' in page and 'a=&quot;' in page and '<style' not in page and '<link' not in page and '<script' not in page
    assert page.count('<img') == 1 and 'src="https://x.example/touch-icon.png"' in page and '<img' not in mail.page('')
    assert all(page.count(f'<{tag}') == page.count(f'</{tag}>') for tag in ('table', 'tr', 'td', 'div', 'a', 'p', 'span'))
