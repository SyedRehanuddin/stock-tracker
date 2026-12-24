"""The Telegram bot. Telegram brings every message to /api/tracker/telegram/webhook.

A chat is one connected account. Every command calls the same function as the website's button, so
limits, ownership and wording are the same in both places.
"""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import hmac
import re
from threading import Lock
from time import monotonic
from uuid import UUID

from fastapi import APIRouter, Body, Depends, Request
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert

from ..auth.dependencies import get_runtime
from ..auth.service import AuthFailure
from ..database.base import utc_now
from ..database.models import AccountStatus, User
from . import cards, chart, choice_routes, limits, routes, telegram
from .models import TrackerBotUpdate, TrackerTelegram
from .providers import CheckFailed
from .routes import Changes, NewProduct, Service

router = APIRouter(prefix='/api/tracker/telegram', tags=['telegram bot'])
CHECKS = ThreadPoolExecutor(3, thread_name_prefix='bot-check')  # A check can take over a minute.
REMEMBER = timedelta(days=2)  # Telegram gives up after one.
SORRY = 'Something went wrong here. Try again in a minute.'
AMOUNT = re.compile(r'(?:₹|rs\.?|inr)?\s*(\d[\d,]{0,12}(?:\.\d{1,2})?)\s*(?:/-)?', re.I)


class NotConnected(AuthFailure):
    def __init__(self):
        super().__init__(401, 'This chat isn’t connected to an account.')


class ChatService(Service):
    """The website's service, signed in by chat number instead of by session."""
    def user(self, session, chat_id, *, lock=False):
        people = select(User).join(TrackerTelegram, TrackerTelegram.user_id == User.id).where(
            TrackerTelegram.chat_id == chat_id, User.status == AccountStatus.ACTIVE)
        found = session.scalars(people.with_for_update(of=User) if lock else people).all()
        if len(found) != 1:  # Two accounts in one chat can only be left over from before the bot.
            raise NotConnected
        return found[0].id


class Visits:
    """Ignores a chat that writes faster than a person can."""
    def __init__(self):
        self.lock, self.seen = Lock(), {}

    def welcome(self, chat_id):
        now = monotonic()
        with self.lock:
            if len(self.seen) > 1000:
                self.seen = {chat: times for chat, times in self.seen.items() if times[-1] > now - 60}
            times = self.seen.setdefault(chat_id, deque(maxlen=limits.BOT_MESSAGES_PER_MINUTE))
            if len(times) == times.maxlen and times[0] > now - 60:
                return False
            times.append(now)
            return True


class Busy:
    """Products being checked right now, so an impatient second press does not spend a second check."""
    def __init__(self):
        self.lock, self.ids = Lock(), set()

    def start(self, id):
        with self.lock:
            if id in self.ids:
                return False
            self.ids.add(id)
            return True

    def stop(self, id):
        with self.lock:
            self.ids.discard(id)


VISITS, BUSY = Visits(), Busy()


def amount(words):
    """'₹3,999', 'Rs. 3999' or '3999' as plain digits, or None."""
    found = AMOUNT.fullmatch((words or '').strip())
    return found[1].replace(',', '') if found else None


class Bot:
    """Answers one message or one pressed button."""
    def __init__(self, service, client, origin, later):
        self.service, self.client, self.origin, self.later = service, client, origin.rstrip('/'), later
        self.token, self.chat = service.keys()['TELEGRAM_BOT_TOKEN'], None

    # Talking to Telegram

    def call(self, method, **payload):
        return telegram.call(self.client, self.token, method, **payload)

    def say(self, card, old=None):
        return telegram.show(self.client, self.token, self.chat, card, old=old)

    # What the account has

    def list(self):
        return routes.products(self.chat, self.service)

    def product(self, id):
        found = next((p for p in self.list().items if p.id == id), None)
        if found is None:
            raise AuthFailure(404, 'You’re no longer watching that product.')
        return found

    def card(self, id, note=None):
        return cards.product(self.product(id), routes.product_details(id, self.chat, self.service), note)

    def change(self, id, **values):
        return routes.change(id, Changes(**values), self.chat, self.service)

    # One update

    def handle(self, update):
        press = update.get('callback_query')
        message = (press or {}).get('message') or update.get('message') or {}
        chat = message.get('chat') or {}
        if chat.get('type') != 'private' or type(chat.get('id')) is not int or not VISITS.welcome(chat['id']):
            return
        self.chat, words = chat['id'], None
        try:
            if press:
                words = self.pressed(press.get('data') or '', message)
            else:
                self.wrote(message)
        except NotConnected:
            self.say(cards.connect(self.origin))
        except AuthFailure as error:
            words = error.detail
            if not press:
                self.say(telegram.Card(cards.escape(words)))
        finally:
            if press:  # Until this answer the button shows that it is waiting.
                try:
                    self.call('answerCallbackQuery', callback_query_id=press['id'], text=(words or '')[:200],
                              show_alert=len(words or '') > 40)
                except CheckFailed:
                    pass  # It was pressed too long ago.

    def wrote(self, message):
        text = (message.get('text') or message.get('caption') or '').strip()
        command = re.fullmatch(r'/([a-z]+)(?:@\w+)?(?:\s+(.*))?', text, re.I | re.S)
        if command:
            return self.command(command[1].lower(), (command[2] or '').strip())
        question = cards.asked(message.get('reply_to_message'))
        if question and text:
            return self.replied(*question, text)
        if re.search(r'amazon\.|amzn\.|flipkart\.', text, re.I) or re.fullmatch('B0[A-Z0-9]{8}', text):
            return self.add(text)
        items = self.list().items
        price = amount(text)
        if price and items:
            return self.say(cards.pick(f'Set {cards.inr(price)} as the target for which product?', items, 't', f':{price}'))
        self.say(telegram.Card('I didn’t understand that. Send me an Amazon.in or Flipkart link to watch it, or press a button.',
                               cards.help_card(self.origin).buttons))

    def command(self, name, rest):
        if name == 'start' and telegram.CODE.fullmatch(rest):
            return self.connect(rest)
        if name in ('start', 'help', 'menu'):
            self.list()  # Someone without an account is shown how to connect one.
            return self.say(cards.help_card(self.origin))
        if name == 'add':
            self.list()
            return self.add(rest) if rest else self.say(cards.how_to_add())
        if name in ('list', 'status'):
            return self.show_list()
        if name == 'alerts':
            return self.choose('', '', None)
        verb = {'check': 'c', 'target': 't', 'chart': 'g', 'pause': 's', 'resume': 's', 'remove': 'r'}.get(name)
        if verb is None:
            return self.say(cards.help_card(self.origin))
        items = self.list().items
        if not items:
            return self.show_list()
        if verb == 's':
            pausing = name == 'pause'
            left = [p for p in items if p.paused != pausing]
            if not left:
                return self.say(telegram.Card('All messages are already paused.' if pausing else 'No messages are paused.',
                                              [[cards.button('‹ All products', 'l')]]))
            if len(left) > 1:
                return self.say(cards.pause_which(left, pausing))
            return self.act('s', left[0].id, str(int(pausing)), None)
        value = ''
        if verb == 't' and rest:
            if amount(rest) is None:
                raise AuthFailure(422, 'Write the target as an amount, such as /target 3999.')
            value = ':' + amount(rest)
        if len(items) == 1:
            return self.act(verb, items[0].id, value[1:], None)
        question = {'c': 'Check the price of which product now?', 'g': 'The price chart of which product?',
                    'r': 'Stop watching which product?', 't': 'Change the target of which product?'}[verb]
        self.say(cards.pick(question, items, verb, value))

    def pressed(self, data, message):
        """Returns the short words Telegram shows over the chat, if any."""
        if not re.fullmatch(r'\+?[a-z](?::[A-Za-z0-9_-]{1,32}(?::[0-9.]{1,16})?)?', data):
            return None
        verb, id, value = (*data.lstrip('+').split(':'), '', '')[:3]
        old = None if data.startswith('+') else message
        if verb == 'k':
            return self.connect(id, switch=True, old=old)
        if verb == 'n':
            self.say(telegram.Card('Nothing was changed.'), old)
        elif verb == 'l':
            self.show_list(old)
        elif verb == 'a':
            self.say(cards.how_to_add(), old)
        elif verb == 'e':
            return self.choose(id, value, old)
        elif verb == 's' and id == 'all':
            for p in self.list().items:
                if p.paused != (value == '1'):
                    self.change(p.id, paused=value == '1')
            self.show_list(old)
            return 'All messages are paused.' if value == '1' else 'Messages are on again.'
        elif re.fullmatch('[0-9a-f]{32}', id):
            return self.act(verb, UUID(id), value, old)
        return None

    def act(self, verb, id, value, old):
        """One thing done to one product. `old` is the message to change, or None to answer in a new one."""
        if verb == 'p':
            self.say(self.card(id), old)
        elif verb == 'c':
            return self.check(id, old)
        elif verb == 'g':
            p = self.product(id)
            png = chart.draw(p, routes.history(id, self.chat, self.service))
            if png is None:
                raise AuthFailure(409, 'The chart starts with the second price, 6 to 12 hours after the first.')
            self.say(cards.chart(p, png), old)
        elif verb == 't' and value:
            p = self.change(id, target=None if value == '0' else value)
            self.say(self.card(id), old)
            return 'Target removed.' if p.target is None else f'Target saved: {cards.inr(p.target)}.'
        elif verb == 't':
            self.say(cards.target(self.product(id)), old)
        elif verb == 'z' and value == '0':
            self.change(id, pin=None)
            self.say(self.card(id), old)
            return 'PIN code removed.'
        elif verb == 'z':
            self.say(cards.pin(self.product(id)), old)
        elif verb in ('y', 'x'):
            self.say(cards.ask(self.product(id), 'target' if verb == 'y' else 'pin'))
        elif verb == 's':
            self.change(id, paused=value == '1')
            self.say(self.card(id), old)
            return 'Messages paused.' if value == '1' else 'Messages are on again.'
        elif verb == 'r' and value == '1':
            name = cards.title(self.product(id))
            routes.remove(id, self.chat, self.service)
            self.say(telegram.Card(f'I stopped watching the {name}.', [[cards.button('‹ All products', 'l')]]), old)
        elif verb == 'r':
            self.say(cards.remove(self.product(id)), old)
        return None

    def choose(self, name, value, old):
        """Shows the choices, after changing one of them if a button named it."""
        given = {}
        if name == 'quiet':
            given = dict(zip(('quiet_from', 'quiet_until'), cards.QUIET if value == '1' else (None, None)))
        elif name in dict(cards.CHOICES):
            given = {name: value == '1'}
        mine = (choice_routes.change(choice_routes.Change(**given), self.chat, self.service) if given
                else choice_routes.read(self.chat, self.service))
        self.say(cards.choices(mine), old)
        return ('Turned on.' if value == '1' else 'Turned off.') if given else None

    def show_list(self, old=None):
        mine = self.list()
        self.say(cards.products(mine.items, mine.capacity, self.origin), old)

    def replied(self, asin, what, text):
        p = next((p for p in self.list().items if p.asin == asin), None)
        if p is None:
            raise AuthFailure(404, 'You’re no longer watching that product.')
        if what == 'pin':
            digits = re.sub(r'\s', '', text)
            if not re.fullmatch('[1-9][0-9]{5}', digits):
                self.say(telegram.Card('A PIN code has six digits and doesn’t start with 0. Try again.'))
                return self.say(cards.ask(p, 'pin'))
            self.change(p.id, pin=digits)
            return self.say(self.card(p.id, f'Prices will be confirmed for {digits}.'))
        if amount(text) is None:
            self.say(telegram.Card('Write only the amount, such as 3999.'))
            return self.say(cards.ask(p, 'target'))
        p = self.change(p.id, target=amount(text))
        self.say(self.card(p.id, f'Target saved: {cards.inr(p.target)}.'))

    def add(self, words):
        mine = self.list()  # First: only members can make the server open a short link.
        asin = routes.product_code(words)
        p = next((p for p in mine.items if p.asin == asin), None)
        if p is not None:
            return self.say(self.card(p.id, 'You’re already watching this one.'))
        p = routes.add(NewProduct(product=asin), self.chat, self.service)
        if p.checked_at is None:
            return self.check(p.id, None)
        self.say(self.card(p.id, 'Added. Set a target price to hear when to buy it.'))

    def check(self, id, old):
        self.product(id)
        if not BUSY.start(id):
            return 'I’m already checking this price.'
        try:
            shown = self.say(self.card(id, 'Checking the price. This can take a minute.'), old)
            self.later(id, shown)
        except BaseException:
            BUSY.stop(id)
            raise
        return None

    def finish_check(self, id, shown):
        try:
            try:
                routes.check_now(id, self.chat, self.service)
                note = None
            except AuthFailure as error:
                note = error.detail
            except Exception as error:
                print(f'A check for the bot stopped ({type(error).__name__}).', flush=True)
                note = SORRY
            self.say(self.card(id, note), shown)
        except Exception as error:  # The product was removed meanwhile, or Telegram is away.
            print(f'The answer to a check was not sent ({type(error).__name__}).', flush=True)
        finally:
            BUSY.stop(id)

    def connect(self, code, *, switch=False, old=None):
        with self.service.scope() as session:
            result = telegram.link(session, self.chat, code, switch=switch)
        if result == 'other':
            self.say(cards.switch(code), old)
        elif result == 'expired':
            self.say(telegram.Card('That link has expired or was already used. Make a new one on the website.',
                [[cards.button('Open the website', url=self.origin + '/#/settings')]]), old)
        else:
            self.say(telegram.Card('<b>Connected.</b> Messages about your products will arrive here.'), old)
            self.show_list()


def first_time(service, update_id):
    """False when this update was handled before. Saved first, so a repeat never does the same thing twice."""
    with service.scope() as session:
        session.execute(delete(TrackerBotUpdate).where(TrackerBotUpdate.created_at < utc_now() - REMEMBER))
        return session.scalar(insert(TrackerBotUpdate).values(id=update_id).on_conflict_do_nothing()
                              .returning(TrackerBotUpdate.id)) is not None


@router.post('/webhook')
def webhook(request: Request, update: dict = Body(), auth=Depends(get_runtime)):
    service, settings = ChatService(auth, request.app.state), request.app.state.browser_settings
    keys = service.keys()
    given = request.headers.get('x-telegram-bot-api-secret-token', '')
    if (keys.get('TELEGRAM_BOT') != 'on' or 'TELEGRAM_BOT_TOKEN' not in keys or settings is None
            or not hmac.compare_digest(given.encode(), telegram.webhook_secret(settings.csrf_key, keys['TELEGRAM_BOT_TOKEN']).encode())):
        raise AuthFailure(404, 'Not found.')
    if type(update.get('update_id')) is not int or not first_time(service, update['update_id']):
        return {}
    later = getattr(request.app.state, 'later', CHECKS.submit)
    with service.client() as client:
        # A check goes on after this request, so it opens its own connection to Telegram.
        def after(id, shown):
            def run():
                with service.client() as own:
                    bot = Bot(service, own, settings.origin, None)
                    bot.chat = answering.chat
                    bot.finish_check(id, shown)
            later(run)
        answering = Bot(service, client, settings.origin, after)
        try:
            answering.handle(update)
        except Exception as error:  # Never an error answer from here on: Telegram would send the message again.
            print(f'The bot could not answer ({type(error).__name__}).', flush=True)
            if answering.chat is not None and not isinstance(error, CheckFailed):
                try:
                    answering.say(telegram.Card(SORRY))
                except CheckFailed:
                    pass
    return {}
