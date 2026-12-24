"""Forgotten passwords: a link by email, and in Telegram when it is connected.

Nothing about a link is stored. Its code holds the account, the end time and a signature made from
the server's private key and the current password hash. A new password changes that hash, so every
link sent before it stops working: each works once, and a copy of the database cannot make one.
The code sits after the # in the address, which browsers never send to a server.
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
from ..tracker.models import TrackerTelegram
from ..tracker.providers import CheckFailed
from ..tracker.routes import Service, service
from .account import AccountSecurityService
from .models import AuthRateLimit, PasswordCredential
from .recovery_schemas import Input, RecoveryRequest
from .routes import peer
from .schemas import LoginInput, RegisterInput
from .security import hash_password
from .service import AuthFailure, rate_key

LINK_MINUTES = 30
WORKERS = ThreadPoolExecutor(2, thread_name_prefix='password-mail')
router = APIRouter(prefix='/api/browser/auth/password', tags=['forgotten password'])


def signature(key, start, password_hash):
    return hmac.new(key, b'stocktracker/password-link/v1\0' + start + password_hash.encode(), hashlib.sha256).digest()


def make_code(key, user_id, password_hash, now=None):
    ends = int(time.time() if now is None else now) + LINK_MINUTES * 60
    start = user_id.bytes + ends.to_bytes(8)
    return base64.urlsafe_b64encode(start + signature(key, start, password_hash)).decode().rstrip('=')


def read_code(code):
    """Return the account, the end time and the two parts the signature check needs."""
    try:
        raw = base64.b64decode(code + '=' * (-len(code) % 4), altchars=b'-_', validate=True)
    except ValueError:
        raise used_up() from None
    if len(raw) != 56:
        raise used_up()
    return UUID(bytes=raw[:16]), int.from_bytes(raw[16:24]), raw[:24], raw[24:]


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


def tell(site: Service, user_id, email, subject, lines, button=None):
    """Send to both places. One failing must not stop the other. Logs never name the person."""
    keys = site.keys()
    with site.scope() as session:
        row = session.get(TrackerTelegram, user_id)
        chat = row.chat_id if row is not None else None
    with site.client() as client:
        if chat is not None and 'TELEGRAM_BOT_TOKEN' in keys:
            words = '\n\n'.join([subject, lines[0], *([button[1]] if button else []), *lines[1:]])
            try:
                telegram.call(client, keys['TELEGRAM_BOT_TOKEN'], 'sendMessage', chat_id=chat, text=words,
                              link_preview_options={'is_disabled': True})
            except CheckFailed as error:
                print(f'Password message not sent: {error}.', flush=True)
        if mail.ready(keys):
            try:
                mail.send(site.scope, client, keys, email, subject, lines, button)
            except CheckFailed as error:
                print(f'Password email not sent: {error}.', flush=True)


def quietly(work, *details):
    try:
        work(*details)
    except Exception as error:  # Only the kind: the text could hold an address.
        print(f'Password message stopped ({type(error).__name__}).', flush=True)


def send_link(site, email, key, origin):
    with site.scope() as session:
        user = session.scalar(select(User).where(User.email == email, User.status == AccountStatus.ACTIVE))
        credential = session.get(PasswordCredential, user.id) if user is not None else None
        if credential is None or not limits.take(session, f'password-link:{limits.address(user.email)}:{utc_now():%Y-%m-%d}',
                                                 limits.PASSWORD_LINKS_PER_DAY):
            return
        user_id, code = user.id, make_code(key, user.id, credential.password_hash)
    tell(site, user_id, email, 'Choose a new Stock Tracker password',
         ['Someone asked for a new password for your account. If it was you, open this link:',
          f'It works once, for {LINK_MINUTES} minutes.', 'If it wasn’t you, do nothing. Your password stays the same.'],
         ('Choose a new password', f'{origin}/#/reset/{code}'))


@router.post('/forgot', status_code=202, response_model=Channels)
def forgot(data: RecoveryRequest, request: Request, site: Service = Depends(service)):
    keys = site.keys()
    channels = Channels(email=mail.ready(keys), telegram='TELEGRAM_BOT_TOKEN' in keys)
    if not channels.email and not channels.telegram:
        raise AuthFailure(503, 'Links can’t be sent right now.')
    site.auth.reserve(data.email, peer(request), 'proof_request')
    # The account is looked up after the answer, so neither its words nor its speed tell whether one exists.
    settings = request.state.browser_settings
    later = getattr(request.app.state, 'later', WORKERS.submit)
    later(quietly, send_link, site, data.email, settings.csrf_key, settings.origin)
    return channels


@router.post('/reset', status_code=204)
def reset(data: NewPassword, request: Request, site: Service = Depends(service)):
    user_id, ends, start, given = read_code(data.code.get_secret_value())
    site.auth.reserve(str(user_id), peer(request), 'proof_consume')
    key = request.state.browser_settings.csrf_key
    with site.scope() as session:
        # The same lock as signing in. Of two uses at once, the second one sees the new password.
        user = session.scalar(select(User).where(User.id == user_id).with_for_update())
        credential = session.get(PasswordCredential, user_id, populate_existing=True) if user is not None else None
        if (credential is None or user.status != AccountStatus.ACTIVE or time.time() >= ends
                or not hmac.compare_digest(given, signature(key, start, credential.password_hash))):
            raise used_up()
        credential.password_hash = hash_password(data.new_password.get_secret_value())
        AccountSecurityService._revoke_all(session, user_id)
        # Wrong guesses before the reset must not keep the owner out after it.
        session.execute(delete(AuthRateLimit).where(AuthRateLimit.key_digest == rate_key('login', 'account', user.email)))
        email = user.email
    later = getattr(request.app.state, 'later', WORKERS.submit)
    later(quietly, tell, site, user_id, email, 'Your Stock Tracker password was changed',
          ['Your password was just changed, and every browser was signed out.',
           'If it wasn’t you, use "Forgot password?" on the sign-in page now.'])
    response = Response(status_code=204)
    clear_cookies(response)
    return response
