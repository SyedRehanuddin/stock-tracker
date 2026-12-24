"""Library password hashing and cryptographically random opaque sessions."""
import hashlib
import secrets
from functools import lru_cache
from threading import BoundedSemaphore
from argon2 import PasswordHasher, exceptions, profiles

HASHER = PasswordHasher.from_parameters(profiles.RFC_9106_LOW_MEMORY)


# Each password check needs 64 MB. The free server has 512 MB, so many logins at once must wait in line.
_AT_ONCE = BoundedSemaphore(2)


def hash_password(password: str) -> str:
    with _AT_ONCE:
        return HASHER.hash(password)


def verify_password(encoded: str, password: str) -> bool:
    try:
        with _AT_ONCE:
            return HASHER.verify(encoded, password)
    except (exceptions.VerificationError, exceptions.InvalidHashError):
        return False


@lru_cache(maxsize=1)
def dummy_hash() -> str:
    # Random unused credential, generated lazily. Unknown users still pay verify cost.
    return hash_password(secrets.token_urlsafe(32))


def new_token() -> str:
    return secrets.token_urlsafe(32)


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode('utf-8')).hexdigest()
