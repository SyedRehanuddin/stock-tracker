"""How the free GitHub machine that cuts products out talks to the site. See cutouts.py.

It proves who it is with a short-lived token that GitHub signs for one workflow of one repository, so there
is no key to keep, leak or renew.
"""
from hashlib import sha256
import re
from threading import Lock
from time import monotonic
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
import jwt
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from ..auth.service import AuthFailure
from ..database.base import utc_now
from . import limits
from .cutouts import FILE, LARGEST, REPOSITORY, checked, waiting
from .models import TrackerCutout
from .routes import Service, service

router = APIRouter(prefix='/api/tracker/cutouts', tags=['cut-outs'])
ISSUER = 'https://token.actions.githubusercontent.com'
WORKFLOW = f'{REPOSITORY}/.github/workflows/{FILE}@refs/heads/main'
KEYS_KEPT = 3600  # Seconds


class Keys:
    """GitHub's public keys, kept for an hour. An unknown key asks once more, but at most once a minute."""
    def __init__(self):
        self.lock, self.read, self.keys = Lock(), None, {}

    def find(self, name, client):
        with self.lock:
            age = None if self.read is None else monotonic() - self.read
            if age is None or age >= KEYS_KEPT or name not in self.keys and age >= 60:
                self.read = monotonic()
                with client() as http:
                    answer = http.get(ISSUER + '/.well-known/jwks')
                    answer.raise_for_status()
                    self.keys = {key.key_id: key.key for key in jwt.PyJWKSet.from_dict(answer.json()).keys}
            return self.keys.get(name)


keys = Keys()


def the_machine(request: Request, tracker: Service = Depends(service)):
    """Only our own workflow on the main branch gets past this."""
    kind, _, token = request.headers.get('authorization', '').partition(' ')
    settings = tracker.site()
    try:
        if kind.lower() != 'bearer' or len(token) > 8192 or settings is None:
            raise jwt.InvalidTokenError
        key = keys.find(jwt.get_unverified_header(token).get('kid'), tracker.client)
        if key is None:
            raise jwt.InvalidTokenError
        claims = jwt.decode(token, key, algorithms=['RS256'], audience=settings.origin, issuer=ISSUER,
                            options={'require': ['exp', 'iat', 'aud', 'iss']}, leeway=30)
        if claims.get('workflow_ref') != WORKFLOW:
            raise jwt.InvalidTokenError
    except Exception:  # Also when GitHub does not answer. The next run tries again.
        raise AuthFailure(401, 'Only the cut-out workflow can use this.') from None
    return tracker


class Photo(BaseModel):
    id: UUID
    photo: str


class Result(BaseModel):
    """A picture, or the reason there is none."""
    model_config = ConfigDict(extra='forbid')
    photo: str = Field(max_length=2048)
    picture: str | None = Field(default=None, max_length=LARGEST * 4 // 3 + 4)
    refused: str | None = Field(default=None, min_length=1, max_length=40, pattern=r'^[a-z ,-]+$')


@router.post('/next', response_model=list[Photo])
def ask(tracker: Service = Depends(the_machine)):
    """What to cut out now. Asking counts as a try, so a photo that breaks the machine is not tried for ever."""
    today, found = f'cutouts:{utc_now():%Y-%m-%d}', []
    with tracker.scope() as session:
        for item_id, photo, tries in list(waiting(session)):
            if not limits.take(session, today, limits.CUTOUTS_PER_DAY):
                break
            fresh = dict(photo=photo, tries=tries, asked_at=utc_now(), code=None, picture=None, refused=None)
            session.execute(insert(TrackerCutout).values(item_id=item_id, **fresh)
                            .on_conflict_do_update(index_elements=[TrackerCutout.item_id], set_=fresh))
            found.append(Photo(id=item_id, photo=photo))
    return found


@router.post('/{item_id}', status_code=204)
def answer(item_id: UUID, result: Result, tracker: Service = Depends(the_machine)):
    if (result.picture is None) == (result.refused is None):
        raise AuthFailure(422, 'Send a picture or a reason.')
    data = checked(result.picture) if result.picture else None
    with tracker.scope() as session:
        made = session.get(TrackerCutout, item_id, with_for_update=True)
        if made is None or made.photo != result.photo:
            raise AuthFailure(409, 'The product is gone or has another photo now.')
        made.picture, made.refused = data, result.refused
        made.code = sha256(data).hexdigest()[:22] if data else None
    return Response(status_code=204)


@router.get('/{code}.webp')
def picture(code: str, tracker: Service = Depends(service)):
    """For anyone who has the address: it is a photo from a shop, and says nothing about who watches it."""
    data = None
    if re.fullmatch('[0-9a-f]{22}', code):
        with tracker.scope() as session:
            data = session.scalar(select(TrackerCutout.picture).where(TrackerCutout.code == code).limit(1))
    if data is None:
        raise AuthFailure(404, 'There is no such picture.')
    # The address comes from the content, so it can be kept for ever.
    return Response(data, media_type='image/webp', headers={'Cache-Control': 'public, max-age=31536000, immutable'})
