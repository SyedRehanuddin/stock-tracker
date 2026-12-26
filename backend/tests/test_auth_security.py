"""Offline security primitives and safe request validation."""
import re
import pytest
from pydantic import ValidationError


def test_password_hash_is_salted_argon2id_and_checks_without_trimming():
    from backend.app.auth.security import hash_password, verify_password
    password='Fictional password 42! '
    first=hash_password(password)
    assert first.startswith('$argon2id$v=19$m=65536,t=3,p=4$')
    assert first!=hash_password(password) and password not in first
    assert verify_password(first,password)
    assert not verify_password(first,password.strip())
    assert not verify_password('corrupt',password)


def test_tokens_are_random_256_bit_values_with_distinct_digests():
    from backend.app.auth.security import new_token, token_digest
    tokens={new_token() for _ in range(100)}
    assert len(tokens)==100
    assert all(re.fullmatch(r'[A-Za-z0-9_-]{43}',t) for t in tokens)
    assert all(re.fullmatch(r'[0-9a-f]{64}',token_digest(t)) and token_digest(t)!=t for t in tokens)
    assert token_digest('a')!=token_digest('b')


def test_signup_normalizes_email_and_hides_password_repr():
    from backend.app.auth.schemas import RegisterInput
    value=RegisterInput(email='  Fictional.User@EXAMPLE.COM ',password='fictional-long-password')
    assert value.email=='fictional.user@example.com'
    assert 'fictional-long-password' not in repr(value)


@pytest.mark.parametrize('change',[{'email':'not-email'},{'email':'x@localhost'},{'password':'short'},
    {'password':'x'*129},{'password':' '*15},{'password':'kettle-42'},{'password':'Password@123'},{'role':'ADMIN'},{'status':'ACTIVE'}, {'password':123},
    {'email':123},{'password':'x'*15+'\x00'}])
def test_signup_rejects_invalid_and_extra_input(change):
    from backend.app.auth.schemas import RegisterInput
    with pytest.raises(ValidationError):
        RegisterInput(**({'email':'fictional@example.com','password':'fictional-long-password'}|change))


@pytest.mark.parametrize('seconds',['0','59','86401','not-a-number',''])
def test_invalid_session_duration_is_sanitized(seconds):
    from backend.app.auth.config import AuthSettings
    with pytest.raises(ValueError) as caught:AuthSettings.from_environment({'AUTH_SESSION_SECONDS':seconds})
    assert str(caught.value)=='AUTH_SESSION_SECONDS must be an integer from 60 to 86400.'


def test_session_duration_default_and_override():
    from backend.app.auth.config import AuthSettings
    assert AuthSettings.from_environment({}).session_seconds==3600
    assert AuthSettings.from_environment({'AUTH_SESSION_SECONDS':'120'}).session_seconds==120


def test_login_response_does_not_expose_token_in_repr():
    from backend.app.auth.schemas import LoginResponse
    from datetime import datetime, UTC
    value=LoginResponse(access_token='FICTIONAL_TOKEN_MARKER',expires_at=datetime.now(UTC))
    assert 'FICTIONAL_TOKEN_MARKER' not in repr(value)
