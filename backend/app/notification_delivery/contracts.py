"""Private claim tickets and conservative, bounded channel outcome policy."""
from dataclasses import dataclass
from datetime import UTC,datetime,timedelta
from enum import StrEnum
import hashlib
import re
import secrets
from uuid import UUID

MAX_GENERATION=9223372036854775807


class DeliveryFailure(RuntimeError):
    """Static operator error; inspect durable state before retrying."""


class Outcome(StrEnum):
    ACCEPTED='ACCEPTED'
    RETRYABLE_FAILURE='RETRYABLE_FAILURE'
    PERMANENT_FAILURE='PERMANENT_FAILURE'
    AMBIGUOUS='AMBIGUOUS'
    AUTHORIZATION_REVOKED='AUTHORIZATION_REVOKED'


def utc_instant(value):
    if not isinstance(value,datetime) or value.utcoffset() is None:
        raise ValueError('An aware UTC instant is required.')
    return value.astimezone(UTC)


def validate_lease_seconds(value):
    if type(value) is not int or not 5<=value<=300:
        raise ValueError('Lease duration must be an integer from 5 to 300 seconds.')
    return value


def new_claim_token():return secrets.token_urlsafe(32)


def token_digest(token):
    if not isinstance(token,str) or not re.fullmatch(r'[A-Za-z0-9_-]{43}',token):
        raise ValueError('Invalid private claim identity.')
    return hashlib.sha256(token.encode('ascii')).hexdigest()


@dataclass(frozen=True,repr=False)
class ClaimTicket:
    job_id: UUID
    generation: int
    token: str
    expires_at: datetime

    def __post_init__(self):
        if type(self.job_id) is not UUID or type(self.generation) is not int or not 1<=self.generation<=MAX_GENERATION:
            raise ValueError('Invalid private claim identity.')
        token_digest(self.token);utc_instant(self.expires_at)

    def __repr__(self):return 'ClaimTicket(private=True)'


@dataclass(frozen=True,repr=False)
class Dispatch:
    ticket: ClaimTicket
    attempt_id: UUID
    channel: str
    message: object


def next_state(channel,outcome,number,now):
    now=utc_instant(now)
    if channel not in {'EMAIL','TELEGRAM'} or type(number) is not int or not 1<=number<=(3 if channel=='EMAIL' else 1):
        raise ValueError('Invalid channel or bounded attempt number.')
    if type(outcome) is not Outcome:raise ValueError('A classified test outcome is required.')
    if outcome==Outcome.ACCEPTED:return 'TEST_ACCEPTED',now,'LOCAL_TEST_ACCEPTED'
    if outcome==Outcome.AUTHORIZATION_REVOKED:return 'CANCELED',now,'AUTHORIZATION_REVOKED'
    if outcome==Outcome.AMBIGUOUS:return 'FAILED',now,'AMBIGUOUS'
    if outcome==Outcome.RETRYABLE_FAILURE:
        if channel=='EMAIL' and number<3:return 'RETRY',now+timedelta(seconds=30*2**(number-1)),None
        return 'FAILED',now,'ATTEMPTS_EXHAUSTED'
    return 'FAILED',now,'PERMANENT_FAILURE'
