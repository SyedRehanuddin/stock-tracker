"""Bounded secret payloads. No response contains a recovery credential."""
from pydantic import BaseModel, ConfigDict, field_validator
from .schemas import LoginInput


class Input(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, hide_input_in_errors=True)


class RecoveryRequest(Input):
    email: str
    _email = field_validator('email')(LoginInput.normalize_email.__func__)
