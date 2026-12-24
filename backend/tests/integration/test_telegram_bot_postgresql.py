"""The Telegram bot on the separate test database, with a made-up Telegram that keeps the real one's rules."""
from datetime import timedelta
from html.parser import HTMLParser
import json
import re

import httpx2
import pytest
from sqlalchemy import delete, func, select, update

from backend.app.browser.config import BrowserSettings
from backend.app.database.base import utc_now
from backend.app.tracker import bot, cards, limits, telegram
from backend.app.tracker.checker import Checker
from backend.app.tracker.models import TrackerBotUpdate, TrackerItem, TrackerTelegram
from backend.tests.integration.test_tracker_postgresql import ASIN, KEYS, MORE, OTHER, PIN, Internet, world  # noqa: F401

pytestmark = pytest.mark.db_integration
ORIGIN, SECRET_KEY = 'https://example.onrender.com', b'k' * 40
ON = KEYS | {'TELEGRAM_BOT': 'on'}


class Words(HTMLParser):
    """Telegram refuses a message whose tags are unknown or not closed."""
    def __init__(self, text):
        super().__init__()
        self.open, self.links = [], []
        self.feed(text)
        assert not self.open

    def handle_starttag(self, tag, attributes):
        assert tag in {'b', 'i', 's', 'a'}
        self.open.append(tag)
        self.links += [value for name, value in attributes if name == 'href']

    def handle_endtag(self, tag):
        assert self.open.pop() == tag


class Phone(Internet):
    """What one person sees in the chat."""
    def __init__(self):
        super().__init__()
        self.chat, self.toasts, self.calls, self.last, self.pictures_work = {}, [], [], 0, True

    def __call__(self, request):
        if request.url.host != 'api.telegram.org' or request.url.path.endswith(('getMe', 'getUpdates')):
            return super().__call__(request)
        method, picture = request.url.path.rsplit('/', 1)[1], None
        if request.headers['content-type'].startswith('multipart/'):
            parts = dict(re.findall(rb'name="(\w+)"\r\n\r\n(.*?)\r\n--', request.content, re.S))
            body = {k.decode(): v.decode() if k in (b'caption', b'photo', b'parse_mode') else json.loads(v) for k, v in parts.items()}
            picture = request.content[request.content.index(b'\x89PNG'):]
        else:
            body = json.loads(request.content)
        self.calls.append((method, body))
        no = httpx2.Response(400, json={'ok': False, 'description': 'Bad Request'})
        if not self.telegram_works:
            return httpx2.Response(500, json={'ok': False})
        if method == 'answerCallbackQuery':
            self.toasts.append(body['text'])
            return httpx2.Response(200, json={'ok': True, 'result': True})
        if method == 'deleteMessage':
            del self.chat[body['message_id']]
            return httpx2.Response(200, json={'ok': True, 'result': True})
        media = body.get('media') or {}
        text = media.get('caption') or body.get('caption') or body.get('text')
        photo = picture or media.get('media') or body.get('photo')
        assert text and body.get('parse_mode', media.get('parse_mode')) == 'HTML'
        links = Words(text).links
        assert len(re.sub('<[^>]+>', '', text)) <= (1024 if photo else 4096)
        for one in (b for row in body['reply_markup'].get('inline_keyboard', []) for b in row):
            assert one['text'] and ('url' in one) != ('callback_data' in one)
            assert len(one.get('callback_data', 'x').encode()) <= 64 and one.get('url', 'https://').startswith('https://')
        if photo and not self.pictures_work:
            return no
        if method.startswith('edit'):
            old = self.chat.get(body['message_id'])
            if old is None or (method == 'editMessageText' and old['photo']):
                return no
            number = body['message_id']
        else:
            self.last += 1
            number = self.last
        self.chat[number] = {'text': text, 'photo': photo, 'markup': body['reply_markup'], 'links': links}
        return httpx2.Response(200, json={'ok': True, 'result': {'message_id': number} | ({'photo': [{}]} if photo else {})})


class Chat:
    def __init__(self, world, number):
        self.world, self.number, self.phone, self.update = world, number, world.internet, number * 1000

    def deliver(self, update, secret=None):
        self.update += 1
        secret = secret or telegram.webhook_secret(SECRET_KEY, 't')
        return self.world.client.post('/api/tracker/telegram/webhook', json={'update_id': self.update} | update,
                                      headers={'X-Telegram-Bot-Api-Secret-Token': secret})

    def write(self, text, **more):
        chat = {'id': self.number, 'type': 'private'}
        assert self.deliver({'message': {'message_id': 1, 'chat': chat, 'text': text} | more}).status_code == 200
        return self.newest()

    def newest(self):
        return self.phone.chat[max(self.phone.chat)] if self.phone.chat else None

    def press(self, words, number=None):
        number = number or max(self.phone.chat)
        shown = self.phone.chat[number]
        data = next(b['callback_data'] for row in shown['markup']['inline_keyboard'] for b in row if words in b['text'])
        self.push(data, number, shown['photo'])
        return self.phone.chat.get(number) or self.newest()

    def push(self, data, number=1, photo=None):
        message = {'message_id': number, 'chat': {'id': self.number, 'type': 'private'}} | ({'photo': [{}]} if photo else {})
        assert self.deliver({'callback_query': {'id': 'q', 'data': data, 'message': message}}).status_code == 200

    def reply(self, text):
        """Answer the question the bot just asked, as Telegram's reply box does."""
        asked = self.newest()
        assert asked['markup']['force_reply'] is True
        return self.write(text, reply_to_message={'entities': [{'type': 'text_link', 'url': u} for u in asked['links']]})


@pytest.fixture
def chat(world, monkeypatch):  # noqa: F811
    phone = Phone()
    client = httpx2.Client(transport=httpx2.MockTransport(phone))
    state = world.client.app.state
    state.tracker_client, state.tracker_keys, state.browser_settings = client, ON, BrowserSettings(ORIGIN, SECRET_KEY)
    state.later = lambda work: work()
    world.internet, world.http = phone, client
    monkeypatch.setattr(bot, 'VISITS', bot.Visits())
    monkeypatch.setattr(limits, 'BOT_MESSAGES_PER_MINUTE', 1000)
    try:
        yield Chat(world, 100)
    finally:
        client.close()
        with world.databases.application.begin() as c:
            c.execute(delete(TrackerBotUpdate))


def connect(chat, who=0):
    code = chat.world.call('POST', '/telegram/link', who).json()['url'].split('start=')[1]
    return chat.write('/start ' + code)


def items(chat, who=0):
    return chat.world.call('GET', '/products', who).json()['items']


def test_only_telegram_can_bring_messages(chat):
    assert chat.deliver({}, secret='wrong').status_code == 404
    chat.world.client.app.state.tracker_keys = KEYS  # The bot is switched off.
    assert chat.deliver({}).status_code == 404
    chat.world.client.app.state.tracker_keys = ON
    for odd in ({}, {'message': {}}, {'message': {'chat': {'id': 5, 'type': 'group'}, 'text': '/list'}}, {'callback_query': {'id': '1'}}):
        assert chat.deliver(odd).status_code == 200
    assert chat.phone.chat == {}


def test_connecting_happens_in_the_chat_and_the_website_sees_it(chat):
    assert 'Connect your account first' in chat.write('/list')['text']
    assert 'Connect your account first' in chat.write('https://amzn.in/d/abc123')['text'] and chat.phone.count('amzn.in') == 0
    connect(chat)
    texts = [m['text'] for m in chat.phone.chat.values()]
    assert 'Connected.' in texts[-2] and 'Start with one thing' in texts[-1]
    assert chat.world.call('POST', '/telegram/confirm').json() == {'linked': True}
    assert not any(r.url.path.endswith('getUpdates') for r in chat.phone.requests)
    assert 'expired' in chat.write('/start ' + 'x' * 32)['text']


def test_a_strangers_link_cannot_take_the_chat_without_a_yes(chat):
    connect(chat, 0)
    assert 'already connected to another' in connect(chat, 1)['text']
    assert chat.world.call('POST', '/telegram/confirm', 1).json() == {'linked': False}
    chat.press('Move it')
    assert [chat.world.call('POST', '/telegram/confirm', who).json()['linked'] for who in (0, 1)] == [False, True]


def test_a_shared_link_is_added_read_and_shown_with_its_photo(chat):
    connect(chat)
    chat.phone.more = MORE | {'image_url': 'https://m.media-amazon.com/images/I/a.jpg'}
    card = chat.write(f'Look at this: https://www.amazon.in/Some-Name/dp/{ASIN}/ref=sr_1_3?crid=1&keywords=x%20y&th=1 nice')
    assert '<b>₹1,000</b>' in card['text'] and 'Your call.' in card['text'] and 'Sold by Shop A' in card['text']
    assert card['photo'] == 'https://m.media-amazon.com/images/I/a._SL800_.jpg'
    assert [p['asin'] for p in items(chat)] == [ASIN]  # The website has it too.
    assert 'already watching' in chat.write(ASIN)['text'] and chat.phone.count('api.brightdata.com') == 1
    assert 'n’t an Amazon.in or Flipkart product' in chat.write('https://www.amazon.com/dp/' + OTHER)['text']


def test_the_limits_of_the_website_hold_in_the_chat(chat, monkeypatch):
    connect(chat)
    chat.write(ASIN)
    for _ in range(limits.CHECK_NOW_PER_DAY - 1):
        chat.write('/check')
    used = chat.phone.count('api.brightdata.com')
    assert 'times a day' in chat.write('/check')['text'] and chat.phone.count('api.brightdata.com') == used == limits.CHECK_NOW_PER_DAY
    monkeypatch.setattr(limits, 'PRODUCTS_PER_USER', 1)
    assert 'up to 1 products' in chat.write('/add ' + OTHER)['text']


def test_the_target_can_be_picked_typed_and_removed(chat):
    connect(chat); chat.write(ASIN)
    screen = chat.press('Target price')
    offers = [b['text'] for row in screen['markup']['inline_keyboard'] for b in row]
    assert offers[:3] == ['₹950, 5% less', '₹900, 10% less', '₹800, 20% less']
    assert 'Not yet.' in chat.press('10% less')['text'] and items(chat)[0]['target'] == '900.00'
    assert chat.phone.toasts[-1] == 'Target saved: ₹900.'
    chat.press('Target price'); chat.press('Type a price')
    assert 'only the amount' in [chat.reply('cheap'), *chat.phone.chat.values()][-2]['text']
    assert 'Buy it.' in chat.reply('₹1,200')['text'] and items(chat)[0]['target'] == '1200.00'
    chat.write('/target 1,100')
    assert items(chat)[0]['target'] == '1100.00'
    assert 'which product' in chat.write('950')['text']
    chat.press('Test product')
    assert items(chat)[0]['target'] == '950.00'
    chat.press('Target price'); chat.press('No target')
    assert items(chat)[0]['target'] is None


def test_the_pin_code_is_set_and_removed(chat):
    connect(chat); chat.write(ASIN)
    chat.press('PIN code'); chat.press('Type a PIN code')
    chat.reply('12')
    assert f'PIN code {PIN}' in chat.reply('700 001')['text'] and items(chat)[0]['pin'] == PIN
    chat.press('PIN code'); chat.press('Remove the PIN code')
    assert items(chat)[0]['pin'] is None


def test_paused_products_are_checked_but_send_nothing(chat):
    connect(chat); chat.write(ASIN); chat.write(OTHER)
    assert 'which product' in chat.write('/pause')['text']
    chat.press('Pause all')
    assert [p['paused'] for p in items(chat)] == [True, True] and '🔕' in chat.newest()['text']
    world, before = chat.world, len(chat.phone.chat)
    world.internet.price = 900
    world_run(chat)
    assert len(chat.phone.chat) == before and items(chat)[0]['price'] == '900.00'
    assert 'already paused' in chat.write('/pause')['text']
    chat.write('/resume'); chat.press('Test product')
    assert sorted(p['paused'] for p in items(chat)) == [False, True]
    world.internet.price = 800
    assert world_run(chat)['alerts_sent'] == 1


def world_run(chat):
    with chat.world.databases.application.begin() as c:
        c.execute(update(TrackerItem).values(next_check_at=utc_now() - timedelta(minutes=1)))
    return Checker(chat.world.databases.application, chat.world.http, chat.world.client.app.state.tracker_keys).run()


def test_removing_asks_first(chat):
    connect(chat); chat.write(ASIN)
    assert 'Stop watching' in chat.press('Remove')['text']
    chat.press('Keep it')
    assert len(items(chat)) == 1
    chat.press('Remove'); chat.press('Yes, stop')
    assert items(chat) == [] and 'stopped watching' in chat.newest()['text']


def test_the_chart_is_a_picture_and_leads_back(chat):
    connect(chat); chat.write(ASIN)
    chat.press('Price chart')
    assert 'second price' in chat.phone.toasts[-1]
    chat.phone.price = 900
    world_run(chat)
    card = max(n for n, m in chat.phone.chat.items() if 'Checked' in m['text'])
    assert chat.press('Price chart', card)['photo'].startswith(b'\x89PNG')
    assert 'Checked' in chat.press('Back', card)['text']
    chat.press('All products')
    assert 'Your products.' in chat.newest()['text']


def test_an_alert_is_dressed_up_and_its_buttons_leave_it_alone(chat):
    connect(chat)
    chat.phone.more = MORE | {'image_url': 'https://m.media-amazon.com/images/I/a.jpg', 'title': 'Tom & <Jerry> buds'}
    chat.write(ASIN); chat.write('/target 900')
    chat.phone.price = 899.5
    assert world_run(chat)['alerts_sent'] == 1
    number, alert = max(chat.phone.chat), chat.newest()
    assert alert['text'].startswith('<b>Buy it.</b>\nTom &amp; &lt;Jerry&gt; buds') and alert['photo']
    assert 'Price: <b>₹899.50</b>' in alert['text'] and 'Your target: ₹900' in alert['text'] and 'Lowest seen: ₹899.50' in alert['text']
    chat.press('Change target', number); chat.press('Price chart', number); chat.press('Pause messages', number)
    assert chat.phone.chat[number] == alert and items(chat)[0]['paused'] is True
    saved = next(u for u in chat.world.call('GET', '/updates').json() if u['kind'] == 'alert')
    assert saved['text'] == 'At or below your target price' and saved['product_id']  # The Updates page reads it as before.


def test_an_alert_survives_a_picture_telegram_cannot_open_and_an_outage(chat):
    connect(chat)
    chat.phone.more = {'image_url': 'https://m.media-amazon.com/images/I/a.jpg'}
    chat.write(ASIN); chat.write('/target 900')
    chat.phone.price, chat.phone.telegram_works = 850, False
    before = len(chat.phone.chat)
    assert world_run(chat)['alerts_waiting'] == 1 and len(chat.phone.chat) == before
    chat.phone.telegram_works, chat.phone.pictures_work = True, False
    assert world_run(chat)['alerts_sent'] == 1
    assert chat.newest()['photo'] is None and 'Buy it.' in chat.newest()['text']


def test_without_the_bot_alerts_stay_as_they_were(chat):
    connect(chat); chat.write(ASIN); chat.write('/target 900')
    chat.world.client.app.state.tracker_keys = KEYS
    chat.phone.price = 850
    sent = []
    chat.phone.__class__ = type('Plain', (Phone,), {'__call__': lambda self, r: (sent.append(json.loads(r.content)) or httpx2.Response(
        200, json={'ok': True, 'result': {}})) if r.url.host == 'api.telegram.org' else Internet.__call__(self, r)})
    assert world_run(chat)['alerts_sent'] == 1
    assert set(sent[0]) == {'chat_id', 'text'} and sent[0]['text'].startswith('At or below your target price\nTest product\nPrice: ₹850.00')


def test_a_repeated_message_is_done_once(chat):
    connect(chat)
    message = {'message': {'message_id': 1, 'chat': {'id': 100, 'type': 'private'}, 'text': ASIN}, 'update_id': 7}
    for _ in range(3):
        assert chat.deliver(message).status_code == 200
    assert chat.phone.count('api.brightdata.com') == 1
    with chat.world.databases.application.begin() as c:
        c.execute(update(TrackerBotUpdate).values(created_at=utc_now() - timedelta(days=3)))
    chat.write('/help')
    assert chat.world.scalar(select(func.count()).select_from(TrackerBotUpdate)) == 1


def test_nobody_can_press_a_button_for_another_persons_product(chat):
    connect(chat, 0)
    chat.world.add(1, product=OTHER, target='500')
    theirs = items(chat, 1)[0]['id'].replace('-', '')
    for data in (f'p:{theirs}', f'c:{theirs}', f'g:{theirs}', f't:{theirs}:1', f's:{theirs}:1', f'r:{theirs}:1', f'z:{theirs}:0', f'y:{theirs}',
                 'p:x', 'k:' + 'a' * 32, '', 'zz', 'p:' + 'g' * 32, "t:'; drop"):
        chat.push(data)
    left = items(chat, 1)[0]
    assert left['target'] == '500.00' and not left['paused'] and chat.phone.count('api.brightdata.com') == 0


def test_two_accounts_left_in_one_chat_must_connect_again(chat):
    with chat.world.databases.application.begin() as c:
        for who in (0, 1):
            c.execute(TrackerTelegram.__table__.insert().values(user_id=chat.world.users[who], chat_id=100))
    assert 'Connect your account first' in chat.write('/list')['text']
    connect(chat, 0); chat.press('Move it')
    assert 'Start with one thing' in chat.newest()['text']


def test_a_flood_is_ignored(chat, monkeypatch):
    monkeypatch.setattr(limits, 'BOT_MESSAGES_PER_MINUTE', 3)
    for _ in range(6):
        chat.write('/help')
    assert len(chat.phone.chat) == 3


def test_every_command_in_the_menu_answers(chat):
    connect(chat); chat.write(ASIN); chat.write(OTHER)
    for name, _ in telegram.COMMANDS:
        before = max(chat.phone.chat)
        chat.write('/' + name + '@test_bot')
        assert max(chat.phone.chat) > before, name
    assert 'didn’t understand' in chat.write('hello')['text']
    assert 'didn’t understand' in chat.write('', photo=[{}])['text']


def test_an_unexpected_failure_says_sorry_and_is_not_repeated(chat, monkeypatch):
    connect(chat)
    monkeypatch.setattr(cards, 'help_card', lambda *_: 1 / 0)
    assert chat.write('/help')['text'] == bot.SORRY
