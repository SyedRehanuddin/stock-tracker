"""Linking a person's own Telegram chat, and sending them messages."""
from dataclasses import dataclass, field
from datetime import timedelta
import hashlib
import hmac
import json
from pathlib import Path
import re
import secrets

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
    ask: str | None = None  # Opens the reply box with this hint instead of buttons.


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


def show(client, token, chat_id, card, *, old=None):
    """Send a card, or put it in place of `old`, the bot's own message. Returns the message that now holds it."""
    words = {'parse_mode': 'HTML'}
    markup = ({'force_reply': True, 'input_field_placeholder': card.ask} if card.ask
              else {'inline_keyboard': card.buttons})
    picture = card.photo if isinstance(card.photo, bytes) else None
    if old is not None and (card.photo or not old.get('photo')) and not card.ask:
        place = {'chat_id': chat_id, 'message_id': old['message_id'], 'reply_markup': markup}
        try:
            if card.photo:
                return call(client, token, 'editMessageMedia', picture=picture, **place, media={
                    'type': 'photo', 'media': 'attach://picture' if picture else card.photo, 'caption': card.text, **words})
            return call(client, token, 'editMessageText', **place, text=card.text, link_preview_options={'is_disabled': True}, **words)
        except Refused as error:
            if 'not modified' in error.answer:
                return old
            # Too old to change, or Telegram could not open the picture: send it as a new message.
    sent = None
    if card.photo:
        try:
            sent = call(client, token, 'sendPhoto', picture=picture, chat_id=chat_id, caption=card.text, reply_markup=markup,
                        photo='attach://picture' if picture else card.photo, **words)
        except Refused:
            pass  # The words matter more than the picture.
    if sent is None:
        sent = call(client, token, 'sendMessage', chat_id=chat_id, text=card.text, reply_markup=markup,
                    link_preview_options={'is_disabled': True}, **words)
    if old is not None and not card.ask:
        try:
            call(client, token, 'deleteMessage', chat_id=chat_id, message_id=old['message_id'])
        except CheckFailed:
            pass
    return sent


COMMANDS = (('list', 'Your products and their prices'), ('add', 'Watch a new product'), ('target', 'Change a target price'),
    ('chart', 'Price history as a picture'), ('check', 'Check a price now'), ('bought', 'What you bought and what you saved'),
    ('alerts', 'Choose what I tell you about'), ('pause', 'Pause messages or start them again'),
    ('remove', 'Stop watching a product'), ('help', 'How it works'))
# Shown in the empty chat before someone presses Start (at most 512 letters), and on the bot's profile (at most 120).
DESCRIPTION = ('I watch prices on Amazon.in and Flipkart, and message you when it is time to buy.\n\n1. Send me a product link.\n'
    '2. Pick the price you want to pay.\n3. Get a message when it gets there.\n\nIt is free. Press Start to begin.')
ABOUT = 'Name your price. I watch Amazon.in and Flipkart, and message you when it gets there. Free.'
PICTURE = Path(__file__).parent / 'bot-picture.jpg'


def webhook_secret(csrf_key, token):
    """Telegram repeats this with every message. Made from keys the site already has, so there is nothing to save."""
    return hmac.new(csrf_key, b'stocktracker/telegram-webhook/v1\0' + token.encode(), hashlib.sha256).hexdigest()


def switch_on(client, token, origin, csrf_key):
    call(client, token, 'setMyCommands', commands=[{'command': name, 'description': words} for name, words in COMMANDS])
    call(client, token, 'setWebhook', url=origin.rstrip('/') + '/api/tracker/telegram/webhook', max_connections=8,
         allowed_updates=['message', 'callback_query'], secret_token=webhook_secret(csrf_key, token))


def introduce(client, token):
    """The bot's picture and what it says about itself. Telegram allows few of these changes, so they are made only
    when ABOUT is new. It is saved last, so a try that stopped halfway is repeated at the next start."""
    if call(client, token, 'getMyShortDescription').get('short_description') == ABOUT:
        return False
    call(client, token, 'setMyDescription', description=DESCRIPTION)
    call(client, token, 'setMyProfilePhoto', picture=PICTURE.read_bytes(), photo={'type': 'static', 'photo': 'attach://picture'})
    call(client, token, 'setMyShortDescription', short_description=ABOUT)
    return True


def switch_off(client, token):
    """Back to only sending alerts. Waiting messages are kept for the site to read."""
    call(client, token, 'deleteWebhook')
    call(client, token, 'deleteMyCommands')
