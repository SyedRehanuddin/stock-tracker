"""The Telegram bot. Telegram brings every message to /api/tracker/telegram/webhook.

A chat is one connected account. Every command calls the same function as the website's button, so
limits, ownership and wording are the same in both places.
"""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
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
from . import audience, bought, cards, chart, choice_routes, compare_routes, limits, routes, telegram
from .models import TrackerBotUpdate, TrackerTelegram
from .providers import CheckFailed
from .routes import Changes, NewProduct, Service

router = APIRouter(prefix='/api/tracker/telegram', tags=['telegram bot'])
CHECKS = ThreadPoolExecutor(3, thread_name_prefix='bot-check')  # A check can take over a minute.
REMEMBER = timedelta(days=2)  # Telegram gives up after one.
ASKS = {'y': 'target', 'x': 'pin', 'z': 'pin', 'w': 'paid', 'q': 'paid'}  # The button that asks each question
SORRY = 'Something went wrong here. Try again in a minute, or open your list.'
ANSWER_WITHIN = 3600  # Seconds in which a typed number still answers the open question.
GREETINGS = {'hi', 'hello', 'hey', 'hii', 'namaste', 'start', 'menu', 'list', 'products', 'my products'}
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
OPEN = {}  # chat: (message, product code, what was asked, when). Only until a restart: the question itself says the same.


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
        mine = routes.products(self.chat, self.service)
        mine.items.sort(key=cards.closeness)
        return mine

    def product(self, id):
        found = next((p for p in self.list().items if p.id == id), None)
        if found is None:
            raise AuthFailure(404, 'You’re no longer watching that product.')
        return found

    def card(self, id, note=None):
        return cards.product(self.product(id), self.details(id), note)

    def details(self, id):
        return routes.product_details(id, self.chat, self.service)

    def named(self, code):
        """The watched product with this shop code. The part after a dash, which names a colour or size, may be missing."""
        return next((p for p in self.list().items if any(code in (one, one.partition('-')[0]) for one in cards.codes(p))), None)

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
        waiting = OPEN.pop(self.chat, None)
        try:
            if press:
                words = self.pressed(press.get('data') or '', message)
            else:
                self.wrote(message, waiting)
        except NotConnected:
            self.say(cards.connect(self.origin))
        except AuthFailure as error:
            words = error.detail
            if not press:
                self.say(cards.unknown(words))
        finally:
            replied = message.get('reply_to_message') or {}
            for question in {waiting and waiting[0], replied.get('message_id') if cards.asked(replied) else None} - {None}:
                if not press or question != message.get('message_id'):  # Its own button has already changed it.
                    self.clear(question)
            if press:  # Until this answer the button shows that it is waiting.
                try:
                    self.call('answerCallbackQuery', callback_query_id=press['id'], text=(words or '')[:200],
                              show_alert=len(words or '') > 40)
                except CheckFailed:
                    pass  # It was pressed too long ago.

    def clear(self, message_id):
        """Take a question out of the chat once it is answered, or the person went on with something else."""
        try:
            self.call('deleteMessage', chat_id=self.chat, message_id=message_id)
        except CheckFailed:
            pass  # Gone already, or too old.

    def ask(self, p, what, wrong=None, code=None, old=None):
        shown = self.say(cards.ask(p, what, wrong, code), old)
        if len(OPEN) > 1000:
            OPEN.clear()
        OPEN[self.chat] = shown['message_id'], code or p.asin, what, monotonic()

    def wrote(self, message, waiting=None):
        text = (message.get('text') or message.get('caption') or '').strip()
        command = re.fullmatch(r'/([a-z]+)(?:@\w+)?(?:\s+(.*))?', text, re.I | re.S)
        if command:
            return self.command(command[1].lower(), (command[2] or '').strip())
        question = cards.asked(message.get('reply_to_message'))
        if question is None and waiting and monotonic() - waiting[3] < ANSWER_WITHIN and amount(text.replace(' ', '')):
            question = waiting[1:3]  # Typed without the reply box, which people close.
        if question and text:
            return self.answered(*question, text)
        if re.search(r'amazon\.|amzn\.|flipkart\.', text, re.I) or re.fullmatch('B0[A-Z0-9]{8}', text):
            return self.add(text)
        if text.casefold().strip('!. ') in GREETINGS:
            return self.show_list()
        if text.casefold().strip('!?. ') == 'help':
            return self.help()
        items = self.list().items
        if re.search(r'https?://', text, re.I):
            return self.say(cards.unknown('I can only watch products from Amazon and Flipkart.', link=True))
        price = amount(text)
        if text.isdecimal() and 0 < int(text) <= len(items):  # The numbers of the list. Nobody's target is ₹1.
            return self.say(self.card(items[int(text) - 1].id))
        if price and not items:
            return self.say(cards.unknown('You have no products yet. Send me a link first, then pick your price.', link=True))
        if price and items:
            # With one product there is nothing to choose, unless the number is above its price and so may mean something else.
            if len(items) == 1 and items[0].price is not None and Decimal(price) <= items[0].price:
                return self.act('t', items[0].id, price, None)
            return self.say(cards.pick(f'Set {cards.inr(price)} as the target for which product?', items, 't', f':{price}'))
        found = [p for p in items if len(text) > 2 and text.casefold() in (p.name or '').casefold()]
        if len(found) == 1:
            return self.say(self.card(found[0].id))
        if found:
            return self.say(cards.pick('Which one?', found, 'p'))
        self.say(cards.unknown('I didn’t understand that. Send me a product link from Amazon or Flipkart, or press a button below.'))

    def command(self, name, rest):
        if name == 'start' and telegram.CODE.fullmatch(rest):
            return self.connect(rest)
        if name in ('help', 'menu'):
            return self.help()
        if name == 'add':
            return self.add(rest) if rest else self.how_to_add()
        if name == 'start':
            telegram.forget_old_commands(self.client, self.token, [self.chat])
        if name in ('start', 'list', 'status'):
            return self.show_list()
        if name == 'alerts':
            return self.choose('', '', None)
        if name == 'bought':
            return self.show_bought()
        if name in ('users', 'removeuser', 'rename'):  # The first bot had these.
            return self.say(cards.unknown('Names come from the shop now, so there is nothing to rename.' if name == 'rename'
                                          else 'That was for the old bot. Now everyone has their own account, so it isn’t needed.'))
        if name == 'stats' and self.is_owner():
            return self.numbers()
        verb = {'check': 'c', 'target': 't', 'chart': 'g', 'pause': 'm', 'resume': 'm', 'remove': 'r'}.get(name)
        items = self.list().items
        if verb is None:
            return self.say(cards.unknown(f'I don’t know /{name}. Send me a product link from Amazon or Flipkart, or press a button below.'))
        if verb == 'g':
            items = [p for p in items if p.price is not None] or items
        if not items:
            return self.show_list()
        if verb == 'm':
            return self.say(cards.mute(items))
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
            self.say(cards.kept(), old)
        elif verb == 'l':
            self.show_list(old)
        elif verb == 'a':
            self.how_to_add(old)
        elif verb == 'i':
            self.help(old)
        elif verb == 'h':
            self.show_bought(old)
        elif verb == 'e':
            return self.choose(id, value, old)
        elif verb == 'm':
            return self.mute(id, value, old)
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
            both = compare_routes.history(id, self.chat, self.service) if p.shops else ()
            png = chart.draw(p, routes.history(id, self.chat, self.service), both)
            if png is None:
                raise AuthFailure(409, 'The chart starts with the second price, 6 to 12 hours after the first.')
            self.say(cards.chart(p, png, self.details(id)), old)
        elif verb == 't' and value:
            p = self.change(id, target=None if value == '0' else value)
            self.say(self.card(id), old)
            return 'Target removed.' if p.target is None else f'Target saved: {cards.inr(p.target)}.'
        elif verb == 't':
            self.say(cards.target(self.product(id), self.details(id)), old)
        elif verb == 'z' and value == '0':
            self.change(id, pin=None)
            self.say(self.card(id), old)
            return 'PIN code removed.'
        elif verb == 'z' and self.product(id).pin:
            self.say(cards.pin(self.product(id)), old)
        elif verb in ASKS:
            p = self.product(id)
            self.ask(p, ASKS[verb], code=self.at(p, second=verb == 'q') if ASKS[verb] == 'paid' else None, old=old)
        elif verb == 'o':
            self.say(cards.more(self.product(id), self.origin, self.details(id)), old)
        elif verb in ('b', 'f') and value:
            self.buy(id, value, old, self.at(self.product(id), second=verb == 'f'))
        elif verb == 'b':
            self.say(cards.bought(self.product(id)), old)
        elif verb == 's':
            self.change(id, paused=value == '1')
            self.say(self.card(id), old)
            return 'Messages paused.' if value == '1' else 'Messages are on again.'
        elif verb == 'r' and value == '1':
            name = cards.title(self.product(id))
            routes.remove(id, self.chat, self.service)
            self.say(telegram.Card(f'I stopped watching the {name}.', [[cards.button(cards.MINE, 'l')]]), old)
        elif verb == 'r':
            self.say(cards.remove(self.product(id)), old)
        return None

    def is_owner(self):
        with self.service.scope() as session:
            return audience.is_owner(session, self.service.user(session, self.chat))

    def numbers(self):
        counting = getattr(self.service.state, 'audience', None)
        if counting is not None:
            counting.save(lambda: self.service.auth.engine)
        with self.service.scope() as session:
            found = audience.numbers(session)
        self.say(cards.numbers(found))

    def help(self, old=None):
        self.list()  # Someone without an account, or who deleted it, is shown how to connect one.
        self.say(cards.help_card(self.origin), old)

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

    def mute(self, name, value, old):
        for p in self.list().items if value else ():
            if name in ('all', p.id.hex) and p.paused != (value == '1'):
                self.change(p.id, paused=value == '1')
        self.say(cards.mute(self.list().items), old)
        return {'1': 'Messages paused.', '0': 'Messages are on again.'}.get(value)

    def show_list(self, old=None, news=None):
        mine = self.list()
        self.say(cards.products(mine.items, mine.capacity, news), old)

    def show_bought(self, old=None):
        self.say(cards.purchases(bought.purchases(self.chat, self.service), self.origin), old)

    def how_to_add(self, old=None):
        mine = self.list()
        self.say(cards.how_to_add() if len(mine.items) < mine.capacity else cards.full(mine.items, mine.capacity), old)

    @staticmethod
    def at(p, *, second):
        """The code of one of its two shops, as the buttons of cards.bought() mean it. None when it has only one."""
        return p.shops[int(second)].asin if p.shops else None

    def buy(self, id, paid, old=None, code=None):
        self.say(cards.was_bought(bought.buy(id, bought.Bought(paid=paid, asin=code), self.chat, self.service), self.origin, code is not None), old)

    def answered(self, code, what, text):
        p = self.named(code)
        if p is None:
            raise AuthFailure(404, 'You’re no longer watching that product.')
        at, text = code if what == 'paid' and p.shops else None, re.sub(r'\s', '', text)
        if what == 'pin' and not re.fullmatch('[1-9][0-9]{5}', text):
            return self.ask(p, 'pin', 'A PIN code has six digits and doesn’t start with 0. Try again.')
        if what != 'pin' and amount(text) is None:
            return self.ask(p, what, 'Write only the amount, such as 3999.', at)
        try:
            if what == 'pin':
                self.change(p.id, pin=text)
                self.say(self.card(p.id, f'PIN code saved. {cards.pin_rule(text)}'))
            elif what == 'paid':
                self.buy(p.id, amount(text), code=at)
            else:
                p = self.change(p.id, target=amount(text))
                self.say(self.card(p.id, f'Target saved: {cards.inr(p.target)}.'))
        except AuthFailure as error:
            if error.status != 422:
                raise
            self.ask(p, what, error.detail, at)  # Too much or too little: they can type it again at once.

    def add(self, words):
        mine = self.list()  # First: only members can make the server open a short link.
        try:
            asin = routes.product_code(words)
        except AuthFailure as error:
            return self.say(cards.unknown(error.detail, link=True))
        p = self.named(asin)
        if p is not None:
            return self.say(self.card(p.id, 'You’re already watching this one.'))
        if len(mine.items) >= mine.capacity:
            return self.say(cards.full(mine.items, mine.capacity))
        p = routes.add(NewProduct(product=asin), self.chat, self.service)
        if p.checked_at is None:
            return self.check(p.id, None)
        self.say(self.card(p.id, 'Added.'))
        routes.cut_out(self.service)

    def check(self, id, old):
        p = self.product(id)
        if not BUSY.start(id):
            return 'I’m already checking this price.'
        try:
            shown = self.say(cards.first_check(p) if p.checked_at is None else cards.product(p, self.details(id), cards.checking(p), busy=True), old)
            self.later(id, shown)
        except BaseException:
            BUSY.stop(id)
            raise
        return None

    def finish_check(self, id, shown):
        try:
            before = self.product(id)
            try:
                note = cards.checked(before, routes.check_now(id, self.chat, self.service))
            except AuthFailure as error:
                note = error.detail
            except Exception as error:
                print(f'A check for the bot stopped ({type(error).__name__}).', flush=True)
                note = 'The price couldn’t be read. Try again in a minute.'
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
            try:  # Pressed a second time, usually.
                self.show_list(old, 'This chat is already connected. You don’t need that link.')
            except NotConnected:
                self.say(cards.old_link(self.origin), old)
        else:
            self.show_list(old, 'Connected. Your messages will arrive here.')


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
                    answering.say(telegram.Card(SORRY, [[cards.button(cards.MINE, 'l')]]))
                except CheckFailed:
                    pass
    return {}
