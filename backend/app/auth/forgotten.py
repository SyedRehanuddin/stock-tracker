"""Forgotten passwords: a link by email, and in Telegram when it is connected.

Links are not stored. A link's code holds the account, the end time, how it was sent and a signature made
with the server's private key, so a copy of the database cannot make one. The code sits after the # in the
address, which browsers never send to a server.

Whoever reads the account's email has the last word, because anybody can type in somebody else's address,
and a chat can be connected from a browser that was left signed in:
- A link by email also disconnects Telegram, and still works after a link in Telegram was used.
- Once an address is confirmed, links only go there if emails can be sent. The chat just hears about it.
Each link works once. In Telegram the signature is made from the chat and the password hash, which every new
password changes. By email it is made from the number of links by email that this account has used.
"""
import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
import hmac
import time
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, SecretStr, field_validator
from sqlalchemy import delete, select

from .. import mail
from ..browser.security import clear_cookies
from ..database.base import utc_now
from ..database.models import AccountStatus, User
from ..tracker import limits, telegram
from ..tracker.models import TrackerEmail, TrackerTelegram, TrackerUsage
from ..tracker.providers import CheckFailed
from ..tracker.routes import Service, service
from .account import AccountSecurityService
from .models import AuthRateLimit, PasswordCredential
from .recovery_schemas import Input, RecoveryRequest
from .routes import peer
from .schemas import LoginInput, RegisterInput
from .security import hash_password
from .service import AuthFailure, login_keys

LINK_MINUTES = 30
EMAIL, TELEGRAM = b'e', b't'
WORKERS = ThreadPoolExecutor(2, thread_name_prefix='password-mail')
router = APIRouter(prefix='/api/browser/auth/password', tags=['forgotten password'])


def used_links(user_id):
    """Counts the links by email that were used. It holds the account's id, so it goes with the account."""
    return f'password-links-used:{user_id}'


def secret(session, user_id, way, password_hash):
    """What makes a link end once it is used. A chat that is no longer connected has no working link either."""
    if way == TELEGRAM:
        return f'{chat_of(session, user_id)}\0{password_hash}'
    row = session.get(TrackerUsage, used_links(user_id), populate_existing=True)
    return str(row.used if row is not None else 0)


def signature(key, start, words):
    return hmac.new(key, b'stocktracker/password-link/v2\0' + start + words.encode(), hashlib.sha256).digest()


def make_code(key, user_id, way, words, now=None):
    """way: EMAIL or TELEGRAM. words: from secret()."""
    ends = int(time.time() if now is None else now) + LINK_MINUTES * 60
    start = user_id.bytes + ends.to_bytes(8) + way
    return base64.urlsafe_b64encode(start + signature(key, start, words)).decode().rstrip('=')


def read_code(code):
    """Return the account, the end time, how it was sent and the two parts the signature check needs."""
    try:
        raw = base64.b64decode(code + '=' * (-len(code) % 4), altchars=b'-_', validate=True)
    except ValueError:
        raise used_up() from None
    if len(raw) != 57 or raw[24:25] not in (EMAIL, TELEGRAM):
        raise used_up()
    return UUID(bytes=raw[:16]), int.from_bytes(raw[16:24]), raw[24:25], raw[:25], raw[25:]


def used_up():
    return AuthFailure(400, 'This link has expired or was already used. Ask for a new one.')


class NewPassword(Input):
    code: SecretStr
    new_password: SecretStr
    _bounded = field_validator('new_password')(LoginInput.bounded_password.__func__)
    _strong = field_validator('new_password')(RegisterInput.password_strength.__func__)


class Channels(BaseModel):
    """What this site can use at all. It is the same answer for every address."""
    email: bool
    telegram: bool
    minutes: int = LINK_MINUTES
    crowded: bool = False  # Many links were asked for from this internet connection, whatever the address.


class Changed(BaseModel):
    telegram_disconnected: bool


def chat_of(session, user_id):
    row = session.get(TrackerTelegram, user_id, populate_existing=True)
    return row.chat_id if row is not None else None


def by_telegram(client, keys, chat, subject, *lines, link=None, style='primary'):
    """Logs never name the person."""
    card = telegram.Card('\n\n'.join([f'<b>{subject}</b>', *lines]), [[{'text': 'Choose a new password', 'url': link, **({'style': style} if style else {})}]] if link else [])
    try:
        telegram.show(client, keys['TELEGRAM_BOT_TOKEN'], chat, card)
    except CheckFailed as error:
        print(f'Password message not sent: {error}.', flush=True)


def by_email(site, client, keys, email, subject, lines, uses, origin, button, tone='wait'):
    try:
        mail.send(site.scope, client, keys, email, subject, lines, button, uses, origin, tone)
        return True
    except CheckFailed as error:
        print(f'Password email not sent: {error}.', flush=True)
        return False


def quietly(work, *details):
    try:
        work(*details)
    except Exception as error:  # Only the kind: the text could hold an address.
        print(f'Password message stopped ({type(error).__name__}).', flush=True)


def send_link(site, email, key, origin, crowded=False):
    """crowded: this visitor asked for many links today, so only a confirmed address still gets an email."""
    keys = site.keys()
    with site.scope() as session:
        user = session.scalar(select(User).where(User.email == email, User.status == AccountStatus.ACTIVE))
        credential = session.get(PasswordCredential, user.id) if user is not None else None
        if credential is None:
            return
        proven, chat = session.get(TrackerEmail, user.id) is not None, chat_of(session, user.id)
        mailed = mail.ready(keys) and (proven or not crowded)
        chat = chat if 'TELEGRAM_BOT_TOKEN' in keys else None
        if not mailed and chat is None or not limits.take(session, f'password-link:{limits.address(email)}:{utc_now():%Y-%m-%d}',
                limits.PASSWORD_LINKS_PER_DAY if proven else limits.UNPROVEN_LINKS_PER_DAY):
            return
        links = {way: f'{origin}/#/reset/' + make_code(key, user.id, way, secret(session, user.id, way, credential.password_hash))
                 for way in (EMAIL, TELEGRAM)}
    subject, asked = 'Choose a new BuyYet password', 'Someone asked for a new password for your account.'
    works, ignore = f'It works once, for {LINK_MINUTES} minutes.', 'If it wasn’t you, do nothing. Your password stays the same.'
    uses = [('password-link:all', limits.PASSWORD_LINKS_PER_DAY_ALL)]
    if not proven:
        uses.append(('password-link:unproven', limits.UNPROVEN_LINKS_PER_DAY_ALL))
    with site.client() as client:
        sent = mailed and by_email(site, client, keys, email, subject, [asked + ' If it was you, press the button.', works, ignore],
                                   uses, origin, ('Choose a new password', links[EMAIL]))
        if chat is not None and proven and mailed:
            where = 'The link is in your email.' if sent else 'The email with the link couldn’t be sent. Try again later.'
            by_telegram(client, keys, chat, subject, f'{asked} {where}', ignore)
        elif chat is not None:
            by_telegram(client, keys, chat, subject, asked + ' If it was you, press the button.', works, ignore, link=links[TELEGRAM])


def tell_changed(site, user_id, email, disconnected, origin):
    """Say it in both places. After a link by email the chat is gone already."""
    keys, subject = site.keys(), 'Your BuyYet password was changed'
    lines = ['Your password was just changed, and every browser was signed out.',
             *(['Telegram was disconnected too. To get messages there again, connect it in Settings.'] if disconnected else []),
             'If it wasn’t you, choose a new password now.']
    link = f'{origin}/#/forgot'  # Asks for a new link. A link that works by itself is only sent to someone who asked for it.
    with site.scope() as session:
        chat = chat_of(session, user_id)
    with site.client() as client:
        if chat is not None and 'TELEGRAM_BOT_TOKEN' in keys:
            by_telegram(client, keys, chat, subject, *lines, link=link, style=None)
        if mail.ready(keys):
            by_email(site, client, keys, email, subject, lines, [('password-notice:all', limits.PASSWORD_NOTICES_PER_DAY_ALL)],
                     origin, ('Choose a new password', link), 'none')


@router.post('/forgot', status_code=202, response_model=Channels)
def forgot(data: RecoveryRequest, request: Request, site: Service = Depends(service)):
    keys = site.keys()
    channels = Channels(email=mail.ready(keys), telegram='TELEGRAM_BOT_TOKEN' in keys)
    if not channels.email and not channels.telegram:
        raise AuthFailure(503, 'Links can’t be sent right now. Try again later.')
    site.auth.reserve(data.email, peer(request), 'proof_request')
    with site.scope() as session:
        channels.crowded = not limits.take_visitor(session, 'password-asks', peer(request), limits.MAILS_ASKED_PER_VISITOR)
    # The account is looked up after the answer, so neither its words nor its speed tell whether one exists.
    settings = request.state.browser_settings
    later = getattr(request.app.state, 'later', WORKERS.submit)
    later(quietly, send_link, site, data.email, settings.csrf_key, settings.origin, channels.crowded)
    return channels


@router.post('/reset', response_model=Changed)
def reset(data: NewPassword, request: Request, response: Response, site: Service = Depends(service)):
    user_id, ends, way, start, given = read_code(data.code.get_secret_value())
    site.auth.reserve(str(user_id), peer(request), 'proof_consume')
    key = request.state.browser_settings.csrf_key
    with site.scope() as session:
        # The same lock as signing in. Of two uses at once, the second one sees the new password.
        user = session.scalar(select(User).where(User.id == user_id).with_for_update())
        credential = session.get(PasswordCredential, user_id, populate_existing=True) if user is not None else None
        if (credential is None or user.status != AccountStatus.ACTIVE or time.time() >= ends
                or not hmac.compare_digest(given, signature(key, start, secret(session, user_id, way, credential.password_hash)))):
            raise used_up()
        credential.password_hash = hash_password(data.new_password.get_secret_value())
        AccountSecurityService._revoke_all(session, user_id)
        # Wrong guesses before the reset must not keep the owner out after it.
        session.execute(delete(AuthRateLimit).where(AuthRateLimit.key_digest.in_(login_keys(user.email, peer(request)))))
        row, disconnected = session.get(TrackerTelegram, user_id), False
        if way == EMAIL:
            limits.take(session, used_links(user_id), 2**31 - 1)
            disconnected = row is not None and row.chat_id is not None
            session.execute(delete(TrackerTelegram).where(TrackerTelegram.user_id == user_id))
            if session.get(TrackerEmail, user_id) is None:  # Only its owner can read this address. No alerts go there yet.
                session.add(TrackerEmail(user_id=user_id, confirmed_at=utc_now()))
        elif row is not None:  # An invitation that somebody made before this must not connect another chat.
            row.code_digest = row.code_expires_at = None
        email = user.email
    later = getattr(request.app.state, 'later', WORKERS.submit)
    later(quietly, tell_changed, site, user_id, email, disconnected, request.state.browser_settings.origin)
    clear_cookies(response)
    return Changed(telegram_disconnected=disconnected)
