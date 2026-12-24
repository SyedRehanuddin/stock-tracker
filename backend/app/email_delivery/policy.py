"""Pure contact authorization and bounded simulated retry decisions."""
from datetime import datetime, timedelta
import hashlib
import re
from uuid import UUID


def contact_digest(email: str) -> str:
    if (not isinstance(email,str) or not 3 <= len(email) <= 320 or email != email.strip().lower()
        or not re.fullmatch(r'[a-z0-9.!#$%&\x27*+/=?^_`{|}~-]+@[a-z0-9.-]+',email)):
        raise ValueError('A normalized contact identity is required.')
    return hashlib.sha256(email.encode('ascii')).hexdigest()


def email_allowed(*,email,verified_digest,verified_at,consented_at,authorization_id,email_enabled,now):
    try:
        return (email_enabled is True and isinstance(authorization_id,UUID)
            and verified_digest == contact_digest(email)
            and all(isinstance(t,datetime) and t.utcoffset() is not None for t in (verified_at,consented_at,now))
            and verified_at <= consented_at <= now)
    except (ValueError,TypeError):return False


def after_attempt(outcome: str,number: int,now: datetime):
    if type(number) is not int or not 1 <= number <= 3 or now.utcoffset() is None:
        raise ValueError('A bounded attempt and aware UTC instant are required.')
    if outcome == 'ACCEPTED':return 'TEST_ACCEPTED',now
    if outcome == 'RETRYABLE_FAILURE' and number < 3:
        return 'RETRY',now+timedelta(seconds=30*2**(number-1))
    if outcome in {'RETRYABLE_FAILURE','PERMANENT_FAILURE','AMBIGUOUS'}:return 'FAILED',now
    raise ValueError('Unsupported local test outcome.')
