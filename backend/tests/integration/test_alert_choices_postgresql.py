"""The messages a person can turn on, on the separate test database with made-up services."""
from datetime import datetime, timedelta
from decimal import Decimal as D
from uuid import uuid4

import pytest
from sqlalchemy import insert, select, update
from sqlalchemy.exc import IntegrityError

from backend.app.database.base import utc_now
from backend.app.database.models import AccountStatus, User
from backend.app.tracker import choices
from backend.app.tracker.models import TrackerAlert, TrackerChoices, TrackerFact, TrackerItem, TrackerPrice, TrackerWatch
from backend.tests.integration.test_alert_emails_postgresql import box  # noqa: F401
from backend.tests.integration.test_telegram_bot_postgresql import chat, connect  # noqa: F401
from backend.tests.integration.test_tracker_postgresql import ASIN, OTHER, PIN, world  # noqa: F401

pytestmark = pytest.mark.db_integration
OFF = {'lowest': False, 'big_drop': False, 'new_seller': False, 'weekly': False, 'quiet_from': None, 'quiet_until': None}


def change(world, statement):  # noqa: F811
    with world.databases.application.begin() as c:
        c.execute(statement)


def choose(world, who=0, **given):  # noqa: F811
    answer = world.call('PATCH', '/alerts', who, json=given)
    assert answer.status_code == 200, answer.text
    return answer.json()


def past(world, *prices, seller=None, asin=ASIN):  # noqa: F811
    """Prices of the last days, one a day, and the newest is what the last check saw."""
    item, now = world.scalar(select(TrackerItem.id).where(TrackerItem.asin == asin)), utc_now()
    for n, price in enumerate(prices):
        at = now - timedelta(days=len(prices) - n)
        change(world, insert(TrackerPrice).values(id=uuid4(), item_id=item, checked_at=at, price=D(price), available=True))
        change(world, insert(TrackerFact).values(id=uuid4(), item_id=item, checked_at=at, seller=seller))
    change(world, update(TrackerItem).where(TrackerItem.id == item).values(price=D(prices[-1]), available=True, name='Test product',
                                                                           checked_at=now - timedelta(days=1)))


def at_india(monkeypatch, hour, day=None):
    """Only what the checker calls now. The database rows keep the real time."""
    now = datetime.now(choices.INDIA)
    fixed = (day or now).replace(hour=hour, minute=30)
    monkeypatch.setattr(choices, 'quiet_people', lambda session, _, real=choices.quiet_people: real(session, fixed))


def test_everything_is_off_and_belongs_to_one_person(world):  # noqa: F811
    assert world.call('GET', '/alerts').json() == OFF and world.client.get('/api/tracker/alerts').status_code == 401
    assert choose(world, lowest=True, weekly=True) == OFF | {'lowest': True, 'weekly': True}
    assert choose(world, quiet_from=22, quiet_until=7, lowest=False) == OFF | {'weekly': True, 'quiet_from': 22, 'quiet_until': 7}
    assert choose(world, quiet_from=None, quiet_until=None, weekly=False) == OFF and choose(world) == OFF
    assert world.call('GET', '/alerts', 1).json() == OFF
    for wrong in ({'quiet_from': 5}, {'quiet_from': 5, 'quiet_until': None}, {'quiet_from': 5, 'quiet_until': 5}, {'quiet_from': 0, 'quiet_until': 17},
                  {'quiet_from': 24, 'quiet_until': 3}, {'lowest': 'maybe'}, {'other': True}):
        assert world.call('PATCH', '/alerts', json=wrong).status_code == 422, wrong
    with pytest.raises(IntegrityError):  # The database refuses half a pair too.
        change(world, update(TrackerChoices).values(quiet_from=3))


def test_without_a_choice_nothing_new_is_sent(world):  # noqa: F811
    world.add(target='500'); world.link(); past(world, *[1000] * 9, seller='Shop A')
    world.internet.price, world.internet.more = 700, {'buybox_seller': 'Shop B'}
    assert world.run()['alerts_sent'] == 0


def test_the_lowest_price_reaches_only_the_person_who_wanted_it(world):  # noqa: F811
    world.add(0, target='500', pin=PIN); world.add(1, target='500'); world.link(0); world.link(1)
    choose(world, lowest=True); past(world, *[1000] * 9)
    world.internet.price = 950
    assert world.run()['alerts_sent'] == 1
    number, text = world.internet.messages[0]
    assert number == 100 and text.startswith('Lowest price in the 9 days we have checked\nTest product\nPrice: ₹950.00')
    assert 'not confirmed for your PIN' in text and world.internet.count('api.clair.im') == 0  # PIN lookups are few.
    assert world.run()['alerts_sent'] == 0  # The same price is not the lowest again.
    saved = next(u for u in world.call('GET', '/updates').json() if u['kind'] == 'alert')
    assert saved['text'].startswith('Lowest price') and saved['product_id'] and saved['name'] == 'Test product'


def test_the_target_message_comes_first_and_only_once(world):  # noqa: F811
    world.add(target='950'); world.link(); choose(world, lowest=True, big_drop=True); past(world, *[1000] * 9)
    world.internet.price = 900
    assert world.run()['alerts_sent'] == 1
    assert world.internet.messages[0][1].startswith('At or below your target price')
    assert world.run()['alerts_sent'] == 0


def test_a_price_refused_at_the_pin_is_not_sent_under_another_name(world):  # noqa: F811
    world.add(target='950', pin=PIN); world.link(); choose(world, lowest=True, big_drop=True); past(world, *[1000] * 9)
    world.internet.price, world.internet.pin_price = 900, 1200
    assert world.run()['alerts_sent'] == 0 and world.run()['alerts_sent'] == 0


def test_a_big_drop_and_a_new_seller(world):  # noqa: F811
    world.add(target='100'); world.link(); choose(world, big_drop=True, new_seller=True); past(world, 1000, 1000, seller='Shop A')
    world.internet.price, world.internet.more = 850, {'buybox_seller': 'Shop A'}
    world.run()
    assert world.internet.messages[-1][1].startswith('Price down 15% this week') and 'Highest in the last 7 days: ₹1,000.00' in world.internet.messages[-1][1]
    world.internet.more = {'buybox_seller': 'Shop B'}
    world.run()
    assert world.internet.messages[-1][1].startswith('New seller') and 'Now sold by Shop B, before by Shop A' in world.internet.messages[-1][1]
    world.internet.more = {'buybox_seller': 'Shop A'}
    world.run(); world.run()
    assert len(world.internet.messages) == 2  # Both shops are known now.


def test_a_restock_above_the_target_is_told_when_a_pin_is_set(world):  # noqa: F811
    """The PIN lookup used to compare the restock with the target and drop the message."""
    world.add(target='500', pin=PIN); world.link(); world.run()
    world.internet.stock = 'Currently unavailable.'
    world.run()
    world.internet.stock = 'In stock'
    assert world.run()['alerts_sent'] == 1 and world.internet.messages[-1][1].startswith('Back in stock')
    assert f'Confirmed for PIN {PIN}' in world.internet.messages[-1][1]


def test_quiet_hours_hold_telegram_and_email_back_and_then_both_come(box, monkeypatch):  # noqa: F811
    world = box.world
    world.add(0, target='1000'); world.add(1, target='1000'); world.link(0); world.link(1); box.turn_on()
    choose(world, quiet_from=22, quiet_until=7)
    at_india(monkeypatch, 23)
    result = box.run()
    assert (result['alerts_sent'], result['emails_sent']) == (1, 0) and world.internet.messages[0][0] == 101  # Only the other person.
    assert next(u for u in world.call('GET', '/updates').json() if u['kind'] == 'alert')['status'] == 'waiting'
    box.change(update(TrackerAlert).values(created_at=utc_now() - timedelta(hours=8)))
    box.change(update(TrackerWatch).values(created_at=utc_now() - timedelta(days=2)))
    from backend.app.tracker.models import TrackerEmail
    box.change(update(TrackerEmail).values(since=utc_now() - timedelta(days=2)))
    monkeypatch.undo(); at_india(monkeypatch, 7)
    result = box.run()
    assert (result['alerts_sent'], result['emails_sent']) == (1, 1)
    assert 'This was the price on ' in world.internet.messages[-1][1] and 'This was the price on ' in box.post.mails[0]['htmlContent']


@pytest.fixture
def sunday(monkeypatch):
    """The summary was due an hour ago."""
    monkeypatch.setattr(choices, 'last_summary_time', lambda now: now - timedelta(hours=1))


def test_the_weekly_summary_comes_once_by_both_ways(box, sunday):  # noqa: F811
    world = box.world
    world.add(target='900'); world.add(product=OTHER); world.link(); box.turn_on()
    choose(world, weekly=True)
    past(world, 1100, 1000)
    assert box.run()['alerts_sent'] == 0  # Turned on after the summary time: the first one comes next Sunday.
    box.change(update(TrackerChoices).values(weekly_since=utc_now() - timedelta(days=7)))
    result = box.run()
    assert (result['alerts_sent'], result['emails_sent']) == (1, 1)
    text = world.internet.messages[-1][1]
    assert text.startswith('Your week\n2 products\n\nTest product\n₹1,000, down ₹100 since ') and '₹100 above your target.' in text and '/dp/' not in text
    assert box.post.mails[-1]['subject'] == 'Your week: 2 products'
    assert box.run()['alerts_sent'] == 0
    saved = next(u for u in world.call('GET', '/updates').json() if u['kind'] == 'alert')
    assert (saved['text'], saved['name'], saved['product_id'], saved['by']) == ('Your week', '2 products', None, ['telegram', 'email'])


def test_no_summary_without_products_when_late_or_for_a_closed_account(world, sunday, monkeypatch):  # noqa: F811
    world.link(0); choose(world, weekly=True)
    week_ago = update(TrackerChoices).values(weekly_since=utc_now() - timedelta(days=7))
    change(world, week_ago)
    assert world.run()['alerts_sent'] == 0
    watch = world.add().json()['id']; world.run()
    world.call('PATCH', f'/products/{watch}', json={'paused': True}); change(world, week_ago)
    assert world.run()['alerts_sent'] == 0
    world.call('PATCH', f'/products/{watch}', json={'paused': False})
    monkeypatch.setattr(choices, 'last_summary_time', lambda now: now - timedelta(hours=30)); change(world, week_ago)
    assert world.run()['alerts_sent'] == 0  # Monday evening is too late. The next one comes in time.
    monkeypatch.setattr(choices, 'last_summary_time', lambda now: now - timedelta(hours=1)); change(world, week_ago)
    change(world, update(User).where(User.id == world.users[0]).values(status=AccountStatus.DISABLED))
    assert world.run()['alerts_sent'] == 0 and world.scalar(select(TrackerAlert.id)) is None


def test_the_choices_can_be_changed_in_the_chat(chat):  # noqa: F811
    connect(chat)
    assert '▫️ Lowest price so far' in str(chat.write('/alerts')['markup'])
    number = max(chat.phone.chat)
    assert '✅ Lowest price so far' in str(chat.press('Lowest price', number)['markup']) and chat.phone.toasts[-1] == 'Turned on.'
    assert '✅ Quiet from 10 PM to 7 AM' in str(chat.press('Quiet', number)['markup'])
    assert chat.world.call('GET', '/alerts').json() == OFF | {'lowest': True, 'quiet_from': 22, 'quiet_until': 7}
    choose(chat.world, quiet_from=23, quiet_until=8)
    chat.write('/alerts')
    assert '▫️ Quiet from 10 PM to 7 AM' in str(chat.press('Quiet from 11 PM to 8 AM')['markup'])
    chat.press('Lowest price')
    assert chat.world.call('GET', '/alerts').json() == OFF and chat.phone.toasts[-1] == 'Turned off.'
    chat.push('e:nothing:1', max(chat.phone.chat))
    assert chat.world.call('GET', '/alerts').json() == OFF


def test_the_summary_in_the_chat_has_buttons_that_work(chat, sunday):  # noqa: F811
    connect(chat); chat.write(ASIN); choose(chat.world, weekly=True)
    change(chat.world, update(TrackerChoices).values(weekly_since=utc_now() - timedelta(days=7)))
    from backend.tests.integration.test_telegram_bot_postgresql import world_run
    assert world_run(chat)['alerts_sent'] == 1
    number, shown = max(chat.phone.chat), chat.newest()
    assert shown['text'].startswith('<b>Your week</b>\n\n<b>Test product</b>\n₹1,000')
    chat.press('My products', number)
    assert 'Test product' in chat.newest()['text']
    chat.press('Choose your messages', number)
    assert 'What should I tell you about?' in chat.newest()['text'] and chat.phone.chat[number] == shown
