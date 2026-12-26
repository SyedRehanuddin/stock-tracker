"""How many people come and what they use, as totals only. Its owner reads them with /stats in the bot.

Visits are added up in memory and saved with the hourly price check: a visit that wrote by itself would
keep the free database awake all day. Whoever came is told apart by a scrambled address that stays in
memory, under a key made anew every day, and is never saved. After a restart a person can count twice.
Change frontend/src/site/Privacy.tsx together with it.
"""
from collections import Counter
from datetime import date, timedelta
from hashlib import sha256
import re
from secrets import token_bytes
from threading import Lock
from typing import Literal

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert

from ..auth.models import UNKNOWN_PEER
from ..database.base import utc_now
from ..database.models import AccountRole, User
from ..database.session import build_session_factory, session_scope
from .insight import INDIA
from .models import TrackerAlert, TrackerEmail, TrackerTelegram, TrackerUsage, TrackerWatch

PEOPLE_PER_DAY = 5000  # More are not told apart, so nobody can fill the memory.
PAGES_PER_PERSON = 40
PAGES_PER_DAY = 50_000
MACHINE = re.compile(r'bot|crawl|spider|slurp|headless|lighthouse|preview|monitor|python|curl|wget|^$', re.I)

router = APIRouter()


def today():
    return utc_now().astimezone(INDIA).date()


class Audience:
    def __init__(self):
        self.lock, self.waiting = Lock(), Counter()
        self.day, self.key, self.people, self.pages = None, b'', Counter(), 0

    def _turn(self):
        """A new day forgets who came the day before."""
        if self.day != today():
            self.day, self.key, self.people, self.pages = today(), token_bytes(32), Counter(), 0

    def note(self, page, address):
        with self.lock:
            self._turn()
            if self.pages >= PAGES_PER_DAY:
                return
            if address != UNKNOWN_PEER:
                person = sha256(self.key + address.encode()).digest()
                if self.people[person] >= PAGES_PER_PERSON:
                    return
                if person in self.people or len(self.people) < PEOPLE_PER_DAY:
                    self.people[person] += 1
                    if self.people[person] == 1:
                        self.waiting[f'visits:{self.day}:people'] += 1
            self.pages += 1
            self.waiting[f'visits:{self.day}:{page}'] += 1

    def save(self, engine):
        """Adds what came since the last time. engine: a function, so the database is left alone when nobody came."""
        with self.lock:
            self._turn()
            counted, self.waiting = self.waiting, Counter()
        if not counted:
            return
        try:
            with session_scope(build_session_factory(engine())) as session:
                for name, times in sorted(counted.items()):
                    session.execute(insert(TrackerUsage).values(name=name, used=times).on_conflict_do_update(
                        index_elements=[TrackerUsage.name], set_={'used': TrackerUsage.used + times}))
        except Exception as error:
            with self.lock:
                self.waiting += counted
            print(f'The visits could not be saved yet ({type(error).__name__}).', flush=True)


class Visit(BaseModel):
    model_config = ConfigDict(extra='forbid')
    page: Literal['home', 'demo', 'register', 'shared']


@router.post('/api/tracker/visit', status_code=204, response_class=Response)
def visit(data: Visit, request: Request):
    if (request.headers.get('sec-fetch-site') in (None, 'same-origin')
            and not MACHINE.search(request.headers.get('user-agent', ''))):
        request.app.state.audience.note(data.page, request.client.host if request.client else UNKNOWN_PEER)


def was_here(session, user_id):
    """Remembers the last day somebody opened their list, and nothing else. Deleting the account deletes it."""
    day = today().toordinal()
    session.execute(insert(TrackerUsage).values(name=f'active:{user_id}', used=day).on_conflict_do_update(
        index_elements=[TrackerUsage.name], set_={'used': day}, where=TrackerUsage.used < day))


def is_owner(session, user_id):
    """Set by hand in the database. No page and no request can give it."""
    return session.get(User, user_id).role == AccountRole.ADMIN


def numbers(session):
    now, week = today(), today() - timedelta(days=6)
    visits = [(date.fromisoformat(name.split(':')[1]), name.split(':')[2], used) for name, used in
              session.execute(select(TrackerUsage.name, TrackerUsage.used).where(TrackerUsage.name.like('visits:%')))]

    def came(kind, since=date.min):
        return sum(used for day, page, used in visits if page == kind and day >= since)

    def count(*conditions):
        return session.scalar(select(func.count()).where(*conditions))
    return {
        'since': min((day for day, _, _ in visits), default=now),
        'today': came('people', now), 'week': came('people', week), 'people': came('people'),
        'pages': {page: came(page) for page in ('home', 'demo', 'register', 'shared')},
        'accounts': count(User.id.is_not(None)), 'new': count(User.created_at >= utc_now() - timedelta(days=7)),
        'active': count(TrackerUsage.name.like('active:%'), TrackerUsage.used >= week.toordinal()),
        'telegram': count(TrackerTelegram.chat_id.is_not(None)), 'email': count(TrackerEmail.since.is_not(None)),
        'watched': count(TrackerWatch.id.is_not(None)),
        'read': session.scalar(select(func.coalesce(func.sum(TrackerUsage.used), 0)).where(
            TrackerUsage.name.regexp_match(r'^brightdata:\d{4}-\d\d$'))),
        'sent': count(or_(TrackerAlert.sent_at.is_not(None), TrackerAlert.mailed_at.is_not(None))),
    }
