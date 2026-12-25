"""Turning price alerts by email on and off, on the website and from the links in the emails."""
from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, SecretStr
from sqlalchemy import select

from .. import mail
from ..auth.dependencies import require_token
from ..auth.recovery_schemas import Input
from ..auth.routes import peer
from ..auth.service import AuthFailure
from ..database.base import utc_now
from ..database.models import AccountStatus, User
from . import emails, limits
from .models import TrackerEmail
from .providers import CheckFailed
from .routes import Service, service

router = APIRouter(tags=['alerts by email'])


class State(BaseModel):
    on: bool
    asked: bool = False  # An email with a link is on its way, and nothing is sent until it is used.


class Code(Input):
    code: SecretStr


@router.post('/api/tracker/email', response_model=State)
def turn_on(request: Request, token: str = Depends(require_token), tracker: Service = Depends(service)):
    keys, site = tracker.keys(), tracker.site()
    with tracker.scope() as session:
        user = session.get(User, tracker.user(session, token, lock=True))
        if site is None or not mail.ready(keys):
            raise AuthFailure(503, 'Emails can’t be sent right now. Try again later.')
        row = session.get(TrackerEmail, user.id)
        if row is not None:  # The address was confirmed before.
            row.since = row.since or utc_now()
            return State(on=True)
        if not limits.take(session, f'email-ask:{limits.address(user.email)}:{utc_now():%Y-%m-%d}', limits.ADDRESS_CHECKS_PER_DAY):
            raise AuthFailure(429, 'The link was already sent several times today. Look in Spam, or try again tomorrow.')
        if not limits.take_visitor(session, 'address-checks', peer(request), limits.MAILS_ASKED_PER_VISITOR):
            raise AuthFailure(429, 'Many of these emails were asked for from your internet connection today. Try again tomorrow, or connect Telegram now.')
        user_id, email = user.id, user.email
    with tracker.client() as client:
        try:
            emails.ask(tracker.scope, client, keys, site, user_id, email)
        except mail.NoneLeft:
            raise AuthFailure(503, 'The site has sent as many emails as it can today. Try again tomorrow.') from None
        except CheckFailed as error:
            print(f'Address check not sent: {error}.', flush=True)
            raise AuthFailure(503, 'The email couldn’t be sent. Try again later.') from None
    return State(on=False, asked=True)


@router.delete('/api/tracker/email', status_code=204)
def turn_off(token: str = Depends(require_token), tracker: Service = Depends(service)):
    with tracker.scope() as session:
        row = session.get(TrackerEmail, tracker.user(session, token))
        if row is not None:
            row.since = None
    return Response(status_code=204)


def named(session, tracker, request, action, code):
    """The person a link belongs to. The link itself is the proof, so nobody has to be signed in."""
    found = emails.read_code(code.get_secret_value())
    if found is not None:
        user_id, raw = found
        tracker.auth.reserve(str(user_id), peer(request), 'proof_consume')
        user = session.scalar(select(User).where(User.id == user_id).with_for_update())
        if user is not None and user.status == AccountStatus.ACTIVE and emails.valid(
                request.state.browser_settings.csrf_key, action, raw, user.email):
            return user_id
    raise AuthFailure(400, 'This link has expired. Ask for a new one in Settings.')


@router.post('/api/browser/auth/email/confirm', status_code=204)
def confirm(data: Code, request: Request, tracker: Service = Depends(service)):
    with tracker.scope() as session:
        user_id, now = named(session, tracker, request, 'confirm', data.code), utc_now()
        row = session.get(TrackerEmail, user_id)
        if row is None:
            session.add(TrackerEmail(user_id=user_id, confirmed_at=now, since=now))
        else:
            row.since = row.since or now
    return Response(status_code=204)


@router.post('/api/browser/auth/email/stop', status_code=204)
def stop(data: Code, request: Request, tracker: Service = Depends(service)):
    with tracker.scope() as session:
        row = session.get(TrackerEmail, named(session, tracker, request, 'stop', data.code))
        if row is not None:
            row.since = None
    return Response(status_code=204)
