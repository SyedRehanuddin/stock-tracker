"""Strict API payloads; no validation response may include submitted inputs."""
from datetime import datetime
from uuid import UUID
from typing import Literal
from email_validator import validate_email, EmailNotValidError
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator
from pydantic_core import PydanticCustomError
from ..database.models import AccountRole, AccountStatus
from .common import is_common

LEAST = 10  # Characters in a new password. The website says the same number (frontend/src/lib/account-security.ts).
TOO_COMMON = 'Many people use this password, so it is easy to guess. Choose another one.'


class LoginInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, hide_input_in_errors=True)
    email: str
    password: SecretStr

    @field_validator('email')
    @classmethod
    def normalize_email(cls, value):
        try:
            return validate_email(value.strip().lower(), check_deliverability=False,
                                  allow_smtputf8=False).normalized.lower()
        except EmailNotValidError:
            raise ValueError('A valid email address is required.') from None

    @field_validator('password')
    @classmethod
    def bounded_password(cls, value):
        raw = value.get_secret_value()
        if not 1 <= len(raw) <= 128 or any(ord(c) < 32 or ord(c) == 127 for c in raw):
            raise ValueError('Password must contain 1 to 128 characters without control characters.')
        try:
            raw.encode('utf-8')
        except UnicodeEncodeError:
            raise ValueError('Password must contain valid Unicode characters.') from None
        return value


class RegisterInput(LoginInput):
    @field_validator('password')
    @classmethod
    def password_strength(cls, value):
        raw = value.get_secret_value()
        if len(raw) < LEAST or not raw.strip():
            raise ValueError(f'Use a password of {LEAST} to 128 characters; spaces are preserved.')
        if is_common(raw):
            raise PydanticCustomError('common_password', TOO_COMMON)
        return value


class AccountResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    email: str
    role: AccountRole
    status: AccountStatus
    created_at: datetime


class LoginResponse(BaseModel):
    access_token: str = Field(repr=False)
    token_type: str = 'bearer'
    expires_at: datetime


class ReauthenticateInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, hide_input_in_errors=True)
    current_password: SecretStr

    _bounded_current = field_validator('current_password')(LoginInput.bounded_password.__func__)


class PasswordChangeInput(ReauthenticateInput):
    new_password: SecretStr

    _bounded_new = field_validator('new_password')(LoginInput.bounded_password.__func__)
    _strong_new = field_validator('new_password')(RegisterInput.password_strength.__func__)


class DeleteAccountInput(ReauthenticateInput):
    confirmation: Literal['DELETE']


class SessionResponse(BaseModel):
    id: UUID
    created_at: datetime
    expires_at: datetime
    revoked_at: datetime | None
    current: bool
    status: Literal['ACTIVE', 'EXPIRED', 'REVOKED']


class SessionPage(BaseModel):
    items: list[SessionResponse]
    next_cursor: UUID | None
