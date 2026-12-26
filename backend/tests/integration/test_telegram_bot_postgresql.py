"""The Telegram bot on the separate test database, with a made-up Telegram that keeps the real one's rules."""
from datetime import timedelta
from html.parser import HTMLParser
import json
import re

import httpx2
import pytest
from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.orm import Session

from backend.app.auth.models import AuthRateLimit
from backend.app.browser.config import BrowserSettings
from backend.app.database.base import utc_now
from backend.app.database.models import User
from backend.app.tracker import audience, bot, cards, limits, telegram
from backend.app.tracker.checker import Checker
from backend.app.tracker.models import TrackerAlert, TrackerBotUpdate, TrackerItem, TrackerTelegram, TrackerUsage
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
        if method == 'deleteMyCommands':
            return httpx2.Response(200, json={'ok': True, 'result': True})
        if method == 'answerCallbackQuery':
            self.toasts.append(body['text'])
            return httpx2.Response(200, json={'ok': True, 'result': True})
        if method == 'deleteMessage':
            self.chat.pop(body['message_id'], None)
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
        buttons = [b for row in shown['markup']['inline_keyboard'] for b in row]
        # A product in a list has its number on the button and its name in the text.
        line = next((n for n in range(1, 11) if re.search(re.escape(cards.number(n)) + '[^\n]*' + re.escape(words), re.sub('<[^>]+>', '', shown['text']))), None)
        data = next(b['callback_data'] for b in buttons if words in b['text'] or line and b['text'].split(' ')[0] == str(line))
        self.push(data, number, shown['photo'])
        return self.phone.chat.get(number) or self.newest()

    def push(self, data, number=1, photo=None):
        message = {'message_id': number, 'chat': {'id': self.number, 'type': 'private'}} | ({'photo': [{}]} if photo else {})
        assert self.deliver({'callback_query': {'id': 'q', 'data': data, 'message': message}}).status_code == 200

    def reply(self, text):
        """Answer the question the bot just asked, as Telegram's reply box does."""
        asked = self.newest()
        assert asked['markup']['force_reply'] is True
        number = max(self.phone.chat)
        return self.write(text, reply_to_message={'message_id': number, 'entities': [{'type': 'text_link', 'url': u} for u in asked['links']]})


@pytest.fixture
def chat(world, monkeypatch):  # noqa: F811
    phone = Phone()
    client = httpx2.Client(transport=httpx2.MockTransport(phone))
    state = world.client.app.state
    state.tracker_client, state.tracker_keys, state.browser_settings = client, ON, BrowserSettings(ORIGIN, SECRET_KEY)
    state.later = lambda work: work()
    world.internet, world.http = phone, client
    monkeypatch.setattr(bot, 'VISITS', bot.Visits())
    monkeypatch.setattr(bot, 'OPEN', {})
    monkeypatch.setattr(limits, 'BOT_MESSAGES_PER_MINUTE', 1000)
    with world.databases.application.begin() as c:
        before = set(c.scalars(select(AuthRateLimit.key_digest)))
    try:
        yield Chat(world, 100)
    finally:
        client.close()
        with world.databases.application.begin() as c:
            c.execute(delete(TrackerBotUpdate))
            c.execute(delete(AuthRateLimit).where(AuthRateLimit.key_digest.not_in(before)))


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
    assert 'Create a free account' in chat.write('/list')['text']
    assert 'Create a free account' in chat.write('https://amzn.in/d/abc123')['text'] and chat.phone.count('amzn.in') == 0
    connect(chat)
    texts = [m['text'] for m in chat.phone.chat.values()]
    assert 'Connected.' in texts[-1] and 'What do you want to buy?' in texts[-1]
    assert chat.world.call('POST', '/telegram/confirm').json() == {'linked': True}
    assert not any(r.url.path.endswith('getUpdates') for r in chat.phone.requests)
    assert 'This chat is already connected. You don’t need that link.' in chat.write('/start ' + 'x' * 32)['text']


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
    assert '<b>₹1,000</b>' in card['text'] and 'Your call.' in card['text']
    assert 'What do you want to pay?' in card['text'] and 'two to four times a day from now on' in card['text']
    assert card['photo'] == 'https://m.media-amazon.com/images/I/a._SS360_CR-220,0,800,360_.jpg'
    assert [p['asin'] for p in items(chat)] == [ASIN]  # The website has it too.
    assert 'already watching' in chat.write(ASIN)['text'] and chat.phone.count('api.brightdata.com') == 1
    assert 'n’t an Amazon or Flipkart product' in chat.write('https://www.amazon.com/dp/' + OTHER)['text']
    assert 'only watch products from' in chat.write('https://www.myntra.com/shoes/1')['text']


def test_the_limits_of_the_website_hold_in_the_chat(chat, monkeypatch):
    connect(chat)
    chat.write(ASIN)
    for _ in range(limits.CHECK_NOW_PER_DAY):  # The first price came by itself and is not counted.
        chat.write('/check')
    used = chat.phone.count('api.brightdata.com')
    assert 'times a day' in chat.write('/check')['text'] and chat.phone.count('api.brightdata.com') == used == limits.CHECK_NOW_PER_DAY + 1
    monkeypatch.setattr(limits, 'PRODUCTS_PER_USER', 1)
    assert 'All 1 places are used.' in chat.write('/add ' + OTHER)['text']
    assert 'All 1 places are used' in chat.write('/add')['text'] and 'All 1 places are used' in chat.write('/list')['text']


def test_the_target_can_be_picked_typed_and_removed(chat):
    connect(chat); chat.write(ASIN)
    assert 'Almost.' in chat.press('₹950')['text'] and items(chat)[0]['target'] == '950.00'  # One press, straight from the product.
    chat.write('/target'); chat.press('Remove target')
    assert items(chat)[0]['target'] is None
    screen = chat.press('Another price')
    offers = [b['text'] for row in screen['markup']['inline_keyboard'] for b in row]
    assert offers[:3] == ['₹950, 5% less', '₹900, 10% less', '₹800, 20% less']
    assert 'Not yet.' in chat.press('10% less')['text'] and items(chat)[0]['target'] == '900.00'
    assert chat.phone.toasts[-1] == 'Target saved: ₹900.'
    chat.press('Change target'); chat.press('Type a price')
    assert 'only the amount' in chat.reply('cheap')['text']
    question = max(chat.phone.chat)
    assert 'Buy it.' in chat.reply('₹1,200')['text'] and items(chat)[0]['target'] == '1200.00' and question not in chat.phone.chat
    chat.write('/target 1,100')
    assert items(chat)[0]['target'] == '1100.00'
    chat.write('950')  # One product, so nothing has to be chosen.
    assert items(chat)[0]['target'] == '950.00'
    assert 'which product' in chat.write('700001')['text'] and items(chat)[0]['target'] == '950.00'  # Above its price: perhaps a PIN code.
    chat.write(OTHER)
    assert 'which product' in chat.write('940')['text']
    chat.press('Test product')
    assert '940.00' in [p['target'] for p in items(chat)]


def test_a_product_opens_by_a_part_of_its_name(chat):
    connect(chat); chat.write(ASIN)
    assert 'Your call.' in chat.write('test PROD')['text']
    chat.write(OTHER)
    assert 'Which one?' in chat.write('test prod')['text'] and 'Your call.' in chat.press('Test product')['text']


def test_the_pin_code_is_set_and_removed(chat):
    connect(chat); chat.write(ASIN)
    chat.press('More'); chat.press('Add PIN code')
    assert 'six digits' in chat.reply('12')['text']
    assert f'the price for {PIN}' in chat.reply('700 001')['text'] and items(chat)[0]['pin'] == PIN
    chat.press('More'); chat.press('Change PIN code'); chat.press('Remove PIN code')
    assert items(chat)[0]['pin'] is None


def test_paused_products_are_checked_but_send_nothing(chat):
    connect(chat); chat.write(ASIN); chat.write(OTHER)
    chat.write('/pause'); chat.press('Pause all')
    assert [p['paused'] for p in items(chat)] == [True, True] and '🔕' in chat.write('/list')['text']
    world, before = chat.world, len(chat.phone.chat)
    world.internet.price = 900
    world_run(chat)
    assert len(chat.phone.chat) == before and items(chat)[0]['price'] == '900.00'
    chat.write('/resume'); chat.press('1 🔕')
    assert sorted(p['paused'] for p in items(chat)) == [False, True] and chat.phone.toasts[-1] == 'Messages are on again.'
    world.internet.price = 800
    assert world_run(chat)['alerts_sent'] == 1


def world_run(chat):
    with chat.world.databases.application.begin() as c:
        c.execute(update(TrackerItem).values(next_check_at=utc_now() - timedelta(minutes=1)))
    return Checker(chat.world.databases.application, chat.world.http, chat.world.client.app.state.tracker_keys).run()


def test_removing_asks_first(chat):
    connect(chat); chat.write(ASIN)
    chat.press('More')
    assert 'Stop watching' in chat.press('Stop watching')['text']
    chat.press('Keep it')
    assert len(items(chat)) == 1
    chat.press('More'); chat.press('Stop watching'); chat.press('Yes, stop')
    assert items(chat) == [] and 'stopped watching' in chat.newest()['text']


def test_the_chart_is_a_picture_and_leads_back(chat):
    connect(chat); chat.write(ASIN)
    chat.press('Price chart')
    assert 'second price' in chat.phone.toasts[-1]
    chat.phone.price = 900
    world_run(chat)
    card = max(n for n, m in chat.phone.chat.items() if 'Checked 2' in m['text'] or 'Checked 1' in m['text'] or 'Checked 3' in m['text'])
    assert chat.press('Price chart', card)['photo'].startswith(b'\x89PNG')
    assert 'Checked' in chat.press('Back', card)['text']
    chat.press('My products')
    assert 'Your products.' in chat.newest()['text']


def test_an_alert_is_dressed_up_and_its_buttons_leave_it_alone(chat):
    connect(chat)
    chat.phone.more = MORE | {'image_url': 'https://m.media-amazon.com/images/I/a.jpg', 'title': 'Tom & <Jerry> buds'}
    chat.write(ASIN); chat.write('/target 900')
    chat.phone.price = 899.5
    assert world_run(chat)['alerts_sent'] == 1
    number, alert = max(chat.phone.chat), chat.newest()
    assert alert['text'].startswith('🟢 <b>Buy it: ₹899.50</b>\nTom &amp; &lt;Jerry&gt; buds') and alert['photo']
    assert '₹0.50 below your target of ₹900' in alert['text'] and 'the lowest price so far' in alert['text']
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
    assert chat.newest()['photo'] is None and 'Buy it: ₹850' in chat.newest()['text']


def test_buying_saves_the_price_and_a_cheaper_one_is_told(chat):
    connect(chat)
    chat.phone.more = {'image_url': 'https://m.media-amazon.com/images/I/a.jpg'}
    chat.write(ASIN)
    assert 'What did you pay' in chat.press('I bought it')['text']
    done = chat.press('today’s price')
    assert 'You paid ₹1,000.' in done['text'] and 'gets clearly cheaper before' in done['text'] and items(chat) == []
    listed = chat.press('Bought')
    assert '<b>What you bought</b>' in listed['text'] and '₹1,000 on ' in listed['text']
    chat.phone.price = 800
    assert world_run(chat)['alerts_sent'] == 1
    alert = chat.newest()
    assert alert['text'].startswith('<b>Cheaper than you paid: ₹800</b>\nTest product') and '₹200 less than the ₹1,000 you paid' in alert['text'] and alert['photo']
    chat.press('Bought')  # An alert stays as it is, so the answer is a new message.
    assert 'At my last check: ₹800, ₹200 less' in chat.newest()['text']


def test_an_amount_paid_can_be_typed_and_an_old_button_buys_nothing_twice(chat):
    connect(chat); chat.write(ASIN)
    number, id = max(chat.phone.chat), items(chat)[0]['id'].replace('-', '')
    chat.press('I bought it'); chat.press('Another amount')
    assert 'only the amount' in chat.reply('cheap')['text']
    assert 'You paid ₹940.50.' in chat.reply('940.50')['text']
    chat.push(f'b:{id}:900', number)
    assert 'no longer watching' in chat.phone.toasts[-1] and len(chat.world.call('GET', '/bought').json()) == 1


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
                 f'b:{theirs}:1', f'b:{theirs}', f'w:{theirs}', f'o:{theirs}', f'm:{theirs}:1', 'm:all:1',
                 'p:x', 'k:' + 'a' * 32, '', 'zz', 'p:' + 'g' * 32, "t:'; drop"):
        chat.push(data)
    left = items(chat, 1)[0]
    assert left['target'] == '500.00' and not left['paused'] and chat.phone.count('api.brightdata.com') == 0


def test_the_updates_page_gives_the_reason_of_old_and_new_alerts(chat):
    connect(chat); chat.write(ASIN)
    link = 'https://www.amazon.in/dp/' + ASIN
    old = ['At or below your target price\nTest product\nPrice: ₹850.00\nYour target: ₹900.00\n' + link, 'Price dropped\nTest product\nPrice: ₹850.00\n' + link,
           'Back in stock\nTest product\nPrice: ₹850.00\nConfirmed for PIN 700001\n' + link]
    with chat.world.databases.application.begin() as c:
        for message in old:
            c.execute(TrackerAlert.__table__.insert().values(user_id=chat.world.users[0], message=message, sent_at=utc_now()))
    chat.write('/target 900'); chat.phone.price = 850
    assert world_run(chat)['alerts_sent'] == 1 and 'Buy it: ₹850' in chat.newest()['text']
    chat.write('/bought'); chat.press('My products'); chat.press('Open it'); chat.press('I bought it'); chat.press('today’s price')
    chat.phone.price = 700
    assert world_run(chat)['alerts_sent'] == 1 and 'Cheaper than you paid: ₹700' in chat.newest()['text']
    told = [u for u in chat.world.call('GET', '/updates').json() if u['kind'] == 'alert']
    assert sorted(u['text'] for u in told) == sorted([m.split('\n')[0] for m in old] + ['At or below your target price', 'Cheaper than you paid'])
    assert {u['name'] for u in told} == {'Test product'} and {u['status'] for u in told} == {'sent'}


def test_old_buttons_do_nothing_after_the_account_is_deleted(chat):
    connect(chat); chat.write(ASIN); chat.write('/target 900')
    chat.phone.price = 850
    assert world_run(chat)['alerts_sent'] == 1
    mine, checks = items(chat)[0]['id'].replace('-', ''), chat.phone.count('api.brightdata.com')
    chat.press('Change target'); chat.press('Type a price')
    question, links = max(chat.phone.chat), chat.newest()['links']
    gone = chat.world.client.post('/api/auth/delete-account', headers={'Authorization': 'Bearer ' + chat.world.tokens[0]},
                                  json={'current_password': 'Fictional tracker password 42!', 'confirmation': 'DELETE'})
    assert gone.status_code == 204
    for data in ('l', 'a', 'i', 'h', 'e:weekly:1', 'm:all:1', f'm:{mine}:1', *(f'{plus}{verb}:{mine}{value}' for plus in ('', '+')
                 for verb, value in [(v, '') for v in 'pcgtzyxwobr'] + [('t', ':800'), ('z', ':0'), ('b', ':800'), ('s', ':1'), ('r', ':1')])):
        chat.push(data)
        assert 'Create a free account' in chat.newest()['text'], data
    chat.press('Change target', next(n for n, m in chat.phone.chat.items() if 'Buy it: ₹850' in m['text']))
    assert 'Create a free account' in chat.newest()['text']
    chat.write('800', reply_to_message={'message_id': question, 'entities': [{'type': 'text_link', 'url': u} for u in links]})
    assert 'Create a free account' in chat.newest()['text']
    chat.write('/list')
    assert 'Create a free account' in chat.newest()['text'] and chat.phone.count('api.brightdata.com') == checks


def test_two_colours_of_one_flipkart_product_are_kept_apart(chat):
    connect(chat)
    link, blue, grey = 'https://www.flipkart.com/galaxy/p/itm94360d23ec184', 'MOBH2Z9ZNJKYDE4D', 'MOBH2ZAYYUN63FV7'
    chat.write(f'{link}?pid={blue}'); card = chat.write(f'{link}?lid=x&pid={grey}')
    assert 'Open on Flipkart' in str(card['markup']) and len(items(chat)) == 2
    assert 'already watching' in chat.write(link)['text']
    chat.write(f'{link}?pid={grey}')
    for screen in ('More', 'Back', 'Another price'):  # The made-up Telegram refuses button data over 64 bytes.
        chat.press(screen)
    chat.press('Type a price'); chat.reply('900')
    assert {p['asin'][-16:]: p['target'] for p in items(chat)} == {blue: None, grey: '900.00'}
    chat.press('I bought it'); chat.press('Another amount'); chat.reply('950')
    assert [p['asin'][-16:] for p in items(chat)] == [blue]
    chat.write('/target 800'); chat.phone.price = 790
    assert world_run(chat)['alerts_sent'] >= 1
    alert = next(n for n, m in chat.phone.chat.items() if 'Buy it: ₹790' in m['text'])
    chat.press('Change target', alert)
    assert 'What do you want to pay?' in chat.newest()['text']


def test_two_accounts_left_in_one_chat_must_connect_again(chat):
    with chat.world.databases.application.begin() as c:
        for who in (0, 1):
            c.execute(TrackerTelegram.__table__.insert().values(user_id=chat.world.users[who], chat_id=100))
    assert 'Create a free account' in chat.write('/list')['text']
    connect(chat, 0); chat.press('Move it')
    assert 'Connected.' in chat.newest()['text'] and 'What do you want to buy?' in chat.newest()['text']


def test_a_flood_is_ignored(chat, monkeypatch):
    monkeypatch.setattr(limits, 'BOT_MESSAGES_PER_MINUTE', 3)
    for _ in range(6):
        chat.write('/help')
    assert len(chat.phone.chat) == 3


def test_a_question_never_stays_behind(chat):
    connect(chat); chat.write(ASIN)

    def ask():
        chat.press('Change target') if items(chat)[0]['target'] else chat.press('Another price')
        before = max(chat.phone.chat)
        question = chat.press('Type a price')
        assert before not in chat.phone.chat and question['markup']['force_reply'] is True  # It takes the place of the card.
        return max(chat.phone.chat)
    number = ask()
    assert 'Your call.' in chat.press('Cancel')['text'] and max(chat.phone.chat) == number  # Back in the same message.
    number = ask()
    assert 'Not yet.' in chat.write('900')['text'] and number not in chat.phone.chat  # Typed without the reply box.
    assert items(chat)[0]['target'] == '900.00'
    number = ask()
    chat.write('/help')
    assert number not in chat.phone.chat and items(chat)[0]['target'] == '900.00'
    chat.write('/list'); chat.press('Open it'); number = ask()
    bot.OPEN.clear()  # The site was started again. The question itself still says what it is about.
    assert 'Almost.' in chat.reply('960')['text'] and number not in chat.phone.chat
    number = ask()
    assert 'What do you want to pay?' in chat.reply('0')['text'] and number not in chat.phone.chat and items(chat)[0]['target'] == '960.00'


def test_commands_of_the_first_bot_get_an_answer_and_leave_the_menu(chat):
    connect(chat); chat.write(ASIN); chat.write(OTHER)
    for words, answer in (('/users', 'old bot'), ('/removeuser 5', 'old bot'), ('/rename', 'nothing to rename'), ('/status', 'Press a number'),
                          ('/resume', 'Pause messages'), ('/chart', 'chart of which'), ('/remove', 'Stop watching which'), ('/pause', 'Pause messages'),
                          ('Hello!', 'Press a number'), ('help', 'How it works'), ('2', 'Your call.')):
        assert answer in chat.write(words)['text'], words
    chat.phone.calls.clear()
    chat.write('/start')
    assert ('deleteMyCommands', {'scope': {'type': 'chat', 'chat_id': 100}, 'language_code': ''}) in chat.phone.calls
    assert telegram.connected(chat.world.databases.application) == [100]


def test_every_command_in_the_menu_answers(chat):
    connect(chat); chat.write(ASIN); chat.write(OTHER)
    for name, _ in telegram.COMMANDS:
        before = max(chat.phone.chat)
        chat.write('/' + name + '@test_bot')
        assert max(chat.phone.chat) > before, name
    assert 'didn’t understand' in chat.write('good evening')['text']
    assert 'didn’t understand' in chat.write('', photo=[{}])['text']


def test_an_unexpected_failure_says_sorry_and_is_not_repeated(chat, monkeypatch):
    connect(chat)
    monkeypatch.setattr(cards, 'help_card', lambda *_: 1 / 0)
    assert chat.write('/help')['text'] == bot.SORRY


def test_only_the_owner_gets_the_numbers(chat):
    unknown = chat.write('/stats')['text']
    assert unknown == chat.write('/nothing')['text']  # Without an account
    with chat.world.databases.application.begin() as c:
        c.execute(delete(TrackerUsage).where(TrackerUsage.name.like('active:%')))  # From people of other tests
    connect(chat); chat.write(ASIN)
    assert chat.write('/stats')['text'] == chat.write('/nothing')['text'].replace('nothing', 'stats')
    assert 'stats' not in dict(telegram.COMMANDS)
    owner, counting = chat.world.users[0], audience.Audience()
    app = chat.world.databases.application
    with app.begin() as c:
        c.execute(update(User).where(User.id == owner).values(role='ADMIN'))
        c.execute(delete(TrackerUsage).where(TrackerUsage.name.like('visits:%')))
        c.execute(insert(TrackerUsage).values([{'name': f'visits:{audience.today() - timedelta(days=ago)}:{kind}', 'used': used}
                                               for ago, kind, used in ((8, 'people', 1000), (6, 'people', 20), (6, 'shared', 7))]))
    for address in ('203.0.113.7', '203.0.113.7', '203.0.113.8'):
        counting.note('home', address)
    chat.world.client.app.state.audience = counting
    try:
        for _ in range(2):  # Asking twice adds nothing twice.
            text = re.sub('<[^>]+>', '', chat.write('/stats')['text'])
            for line in ('Today: 2', 'Last 7 days: 22', ': 1,022', 'Home: 3', 'Demo: 0', 'Public product pages: 7', 'Used in the last 7 days: 1',
                         'With Telegram: 1', 'With email alerts: 0', 'Products watched now: 1'):
                assert line + '\n' in text, line
        assert not counting.waiting
        with Session(app) as session:
            limits.forget(session); session.commit()
            assert audience.numbers(session)['people'] == 1022
            session.execute(update(TrackerUsage).where(TrackerUsage.name == f'active:{owner}').values(used=TrackerUsage.used - 7))
            assert audience.numbers(session)['active'] == 0
    finally:
        del chat.world.client.app.state.audience
        with app.begin() as c:
            c.execute(update(User).where(User.id == owner).values(role='MEMBER'))
            c.execute(delete(TrackerUsage).where(TrackerUsage.name.like('visits:%')))
