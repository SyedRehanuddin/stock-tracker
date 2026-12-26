"""Linking a person's own Telegram chat, and sending them messages."""
from dataclasses import dataclass, field
from datetime import timedelta
import hashlib
import hmac
from io import BytesIO
import json
from pathlib import Path
import re
import secrets

from PIL import Image, ImageOps
from sqlalchemy import select, text as sql

from ..auth.security import token_digest
from ..database.base import utc_now
from .models import TrackerTelegram
from .providers import CheckFailed, Refused, request_json

CODE_MINUTES = 15
LINK_LOCK = 8382745129
CODE = re.compile(r'[A-Za-z0-9_-]{32}')


@dataclass(frozen=True)
class Card:
    """One message: words in Telegram's small HTML, rows of buttons, and perhaps a picture (address or PNG)."""
    text: str
    buttons: list = field(default_factory=list)
    photo: str | bytes | None = None
    ask: bool = False  # Opens the reply box, so the person can type the answer at once.


def call(client, token, method, *, picture=None, **payload):
    content = {'json': payload}
    if picture is not None:  # A file goes as a form, in which everything that is not text is written as JSON.
        content = {'data': {k: v if isinstance(v, str) else json.dumps(v) for k, v in payload.items()},
                   'files': {'picture': ('picture.png', picture, 'image/png') if picture.startswith(b'\x89PNG')
                             else ('picture.jpg', picture, 'image/jpeg')}}
    _, body = request_json('Telegram', client, 'POST', f'https://api.telegram.org/bot{token}/{method}', **content)
    if type(body) is not dict or body.get('ok') is not True:
        raise CheckFailed('Telegram refused the request')
    return body['result']


def username(client, token):
    return call(client, token, 'getMe')['username']


def new_link(session, name, user_id):
    """Return the address that opens the bot called `name`. Pressing Start there sends us the code."""
    code = secrets.token_urlsafe(24)
    row = session.get(TrackerTelegram, user_id)
    if row is None:
        row = TrackerTelegram(user_id=user_id)
        session.add(row)
    row.code_digest = token_digest(code)
    row.code_expires_at = utc_now() + timedelta(minutes=CODE_MINUTES)
    return f'https://t.me/{name}?start={code}'


def link(session, chat_id, code, *, switch=False):
    """Connect the chat that sent this code. Returns 'linked', 'expired', or 'other' when the chat already
    belongs to another account. Then only the person in the chat may switch: anyone can send them a link."""
    session.execute(sql('SELECT pg_advisory_xact_lock(:key)'), {'key': LINK_LOCK})
    row = session.scalar(select(TrackerTelegram).where(TrackerTelegram.code_digest == token_digest(code),
        TrackerTelegram.code_expires_at > utc_now()).with_for_update())
    if row is None:
        return 'expired'
    others = session.scalars(select(TrackerTelegram).where(TrackerTelegram.chat_id == chat_id,
        TrackerTelegram.user_id != row.user_id).with_for_update()).all()
    if others and not switch:
        return 'other'
    for other in others:
        other.chat_id = None
    row.chat_id, row.code_digest, row.code_expires_at = chat_id, None, None
    return 'linked'


def read_links(session, client, token):
    """Only while the bot is off. Link every chat that pressed Start with a valid code. Returns the next update offset."""
    offset = None
    for update in call(client, token, 'getUpdates', timeout=0, allowed_updates=['message']):
        offset = update['update_id'] + 1
        message = update.get('message') or {}
        chat = message.get('chat') or {}
        match = re.fullmatch(r'/start ([A-Za-z0-9_-]{32})', message.get('text') or '')
        if match is None or chat.get('type') != 'private':
            continue
        row = session.scalar(select(TrackerTelegram).where(TrackerTelegram.code_digest == token_digest(match[1]),
                                                           TrackerTelegram.code_expires_at > utc_now()))
        if row is not None:
            row.chat_id, row.code_digest, row.code_expires_at = chat['id'], None, None
    return offset


def forget_updates(client, token, offset):
    """Tell Telegram the messages were handled. Only call this after the links are saved."""
    if offset is not None:
        call(client, token, 'getUpdates', offset=offset, limit=1, timeout=0)


def send(client, token, chat_id, text):
    call(client, token, 'sendMessage', chat_id=chat_id, text=text)


def wide(client, photo):
    """Flipkart can’t put a photo on a wide white picture as Amazon does, see cards.picture(). So that is done here."""
    if not isinstance(photo, str) or '.flixcart.com/' not in photo:
        return photo
    try:
        answer = client.get(photo)
        if answer.status_code != 200 or len(answer.content) > 5_000_000:
            return photo
        with Image.open(BytesIO(answer.content), formats=('JPEG', 'PNG', 'WEBP')) as found:
            if found.width * found.height > 20_000_000:
                return photo
            small = ImageOps.contain(found.convert('RGBA'), (800, 360))
        page = Image.new('RGB', (800, 360), 'white')
        page.paste(small, ((800 - small.width) // 2, (360 - small.height) // 2), small)
        out = BytesIO()
        page.save(out, 'JPEG', quality=88)
        return out.getvalue()
    except Exception as error:  # A larger photo is better than no message.
        print(f'A Flipkart photo was sent as it is ({type(error).__name__}).', flush=True)
        return photo


def show(client, token, chat_id, card, *, old=None):
    """Send a card, or put it in place of `old`, the bot's own message. Returns the message that now holds it."""
    words = {'parse_mode': 'HTML'}
    markup = {'inline_keyboard': card.buttons} | ({'force_reply': True} if card.ask else {})  # Only a new message can open it.
    photo = wide(client, card.photo)
    picture = photo if isinstance(photo, bytes) else None
    if old is not None and (card.photo or not old.get('photo')) and not card.ask:
        place = {'chat_id': chat_id, 'message_id': old['message_id'], 'reply_markup': markup}
        try:
            if card.photo:
                return call(client, token, 'editMessageMedia', picture=picture, **place, media={
                    'type': 'photo', 'media': 'attach://picture' if picture else photo, 'caption': card.text, **words})
            return call(client, token, 'editMessageText', **place, text=card.text, link_preview_options={'is_disabled': True}, **words)
        except Refused as error:
            if 'not modified' in error.answer:
                return old
            # Too old to change, or Telegram could not open the picture: send it as a new message.
    sent = None
    if card.photo:
        try:
            sent = call(client, token, 'sendPhoto', picture=picture, chat_id=chat_id, caption=card.text, reply_markup=markup,
                        photo='attach://picture' if picture else photo, **words)
        except Refused:
            pass  # The words matter more than the picture.
    if sent is None:
        sent = call(client, token, 'sendMessage', chat_id=chat_id, text=card.text, reply_markup=markup,
                    link_preview_options={'is_disabled': True}, **words)
    if old is not None:
        try:
            call(client, token, 'deleteMessage', chat_id=chat_id, message_id=old['message_id'])
        except CheckFailed:
            pass
    return sent


# Only what people need often. The rest is on the buttons, and its command still works for those who type it.
COMMANDS = (('list', 'My products and prices'), ('add', 'Add a product'), ('check', 'Check a price now'), ('target', 'Change a target price'),
    ('bought', 'What I bought and saved'), ('alerts', 'Choose or pause messages'), ('help', 'How it works'))
# Shown in the empty chat before someone presses Start (at most 512 letters), and on the bot's profile (at most 120).
DESCRIPTION = ('Waiting for a better price on Amazon or Flipkart? I message you when it is there.\n\n'
    '1. Send me the product’s link.\n2. Choose the price you want to pay.\n3. Wait for my message.\n\nIt is free. Press Start to begin.')
NAME = 'BuyYet'
ABOUT = 'BuyYet: free price alerts for products on Amazon and Flipkart in India.'
PICTURE = Path(__file__).parent / 'bot-picture.jpg'


def webhook_secret(csrf_key, token):
    """Telegram repeats this with every message. Made from keys the site already has, so there is nothing to save."""
    return hmac.new(csrf_key, b'stocktracker/telegram-webhook/v1\0' + token.encode(), hashlib.sha256).hexdigest()


def switch_on(client, token, origin, csrf_key):
    call(client, token, 'setMyCommands', commands=[{'command': name, 'description': words} for name, words in COMMANDS])
    call(client, token, 'setWebhook', url=origin.rstrip('/') + '/api/tracker/telegram/webhook', max_connections=8,
         allowed_updates=['message', 'callback_query'], secret_token=webhook_secret(csrf_key, token))


def connected(engine):
    with engine.connect() as connection:
        return connection.scalars(select(TrackerTelegram.chat_id).where(TrackerTelegram.chat_id.is_not(None))).all()


def forget_old_commands(client, token, chats):
    """The first bot saved its commands for one chat, and Telegram shows those instead of COMMANDS."""
    for scope in ({'type': 'all_private_chats'}, *({'type': 'chat', 'chat_id': chat} for chat in chats)):
        for language in ('', 'en', 'hi'):
            try:
                call(client, token, 'deleteMyCommands', scope=scope, language_code=language)
            except CheckFailed:
                break  # Someone who blocked the bot, for example. /start tries once more, see bot.py.


def introduce(client, token, chats=tuple):
    """The bot's name, picture and what it says about itself. Telegram allows few of these changes, so they are made only
    when ABOUT is new. It is saved last, so a try that stopped halfway is repeated at the next start.
    chats: reads the connected chats."""
    if call(client, token, 'getMyShortDescription').get('short_description') == ABOUT:
        return False
    forget_old_commands(client, token, chats())
    call(client, token, 'setMyName', name=NAME)
    call(client, token, 'setMyDescription', description=DESCRIPTION)
    call(client, token, 'setMyProfilePhoto', picture=PICTURE.read_bytes(), photo={'type': 'static', 'photo': 'attach://picture'})
    call(client, token, 'setMyShortDescription', short_description=ABOUT)
    return True


def switch_off(client, token):
    """Back to only sending alerts. Waiting messages are kept for the site to read."""
    call(client, token, 'deleteWebhook')
    call(client, token, 'deleteMyCommands')
