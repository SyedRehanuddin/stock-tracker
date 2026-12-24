"""Bounded secret payloads. No response contains a recovery credential."""
import re
from datetime import datetime
from typing import Literal
from pydantic import BaseModel, ConfigDict, SecretStr, field_validator
from .schemas import LoginInput, RegisterInput


class Input(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, hide_input_in_errors=True)


class RecoveryRequest(Input):
    email: str
    _email = field_validator('email')(LoginInput.normalize_email.__func__)


class VerificationInput(Input):
    token: SecretStr

    @field_validator('token')
    @classmethod
    def exact_token(cls, value):
        if not re.fullmatch(r'[A-Za-z0-9_-]{43}', value.get_secret_value()):
            raise ValueError('Invalid proof.')
        return value


class ResetInput(RecoveryRequest, VerificationInput):
    new_password: SecretStr
    _bounded = field_validator('new_password')(LoginInput.bounded_password.__func__)
    _strong = field_validator('new_password')(RegisterInput.password_strength.__func__)


class EmptyInput(Input):
    pass


class RecoveryAccepted(BaseModel):
    message: Literal['If eligible, instructions will be delivered when authorized.'] = 'If eligible, instructions will be delivered when authorized.'
    offline_only: Literal[True] = True
    delivery_enabled: Literal[False] = False


class VerificationStatus(BaseModel):
    email_verified: Literal[False] = False
    offline_only: Literal[True] = True
    delivery_enabled: Literal[False] = False
    offline_verified: bool = False
    verified_at: datetime | None = None
