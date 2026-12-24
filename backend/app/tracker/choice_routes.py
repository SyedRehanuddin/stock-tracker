"""Reading and changing what a person is told about, on the website and in the chat."""
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.dialects.postgresql import insert

from ..auth.dependencies import require_token
from ..auth.service import AuthFailure
from ..database.base import utc_now
from .models import TrackerChoices
from .routes import Body, Service, service

router = APIRouter(prefix='/api/tracker/alerts', tags=['alert choices'])
QUIET_AT_MOST = 16  # Hours. A waiting message is given up after a day.


class Choices(BaseModel):
    lowest: bool = False
    big_drop: bool = False
    new_seller: bool = False
    weekly: bool = False
    quiet_from: int | None = None  # Whole hours in India, 0 to 23. Both are set, or neither.
    quiet_until: int | None = None


class Change(Body):
    lowest: bool | None = None
    big_drop: bool | None = None
    new_seller: bool | None = None
    weekly: bool | None = None
    quiet_from: int | None = Field(default=None, ge=0, le=23)
    quiet_until: int | None = Field(default=None, ge=0, le=23)


def view(row):
    return Choices() if row is None else Choices(lowest=row.lowest, big_drop=row.big_drop, new_seller=row.new_seller,
        weekly=row.weekly_since is not None, quiet_from=row.quiet_from, quiet_until=row.quiet_until)


@router.get('', response_model=Choices)
def read(token: str = Depends(require_token), tracker: Service = Depends(service)):
    with tracker.scope() as session:
        return view(session.get(TrackerChoices, tracker.user(session, token)))


@router.patch('', response_model=Choices)
def change(data: Change, token: str = Depends(require_token), tracker: Service = Depends(service)):
    given = data.model_dump(exclude_unset=True)
    if ('quiet_from' in given) != ('quiet_until' in given) or (data.quiet_from is None) != (data.quiet_until is None):
        raise AuthFailure(422, 'Quiet hours need a start and an end.')
    if data.quiet_from is not None and not 1 <= (data.quiet_until - data.quiet_from) % 24 <= QUIET_AT_MOST:
        raise AuthFailure(422, f'Quiet hours can last from 1 to {QUIET_AT_MOST} hours.')
    with tracker.scope() as session:
        user_id = tracker.user(session, token)
        session.execute(insert(TrackerChoices).values(user_id=user_id).on_conflict_do_nothing())
        row = session.get(TrackerChoices, user_id, with_for_update=True)
        for name in ('lowest', 'big_drop', 'new_seller'):
            if given.get(name) is not None:
                setattr(row, name, given[name])
        if given.get('weekly') is not None:  # The first summary comes on the next Sunday, not at once.
            row.weekly_since = (row.weekly_since or utc_now()) if given['weekly'] else None
        if 'quiet_from' in given:
            row.quiet_from, row.quiet_until = data.quiet_from, data.quiet_until
        session.flush()
        return view(row)
