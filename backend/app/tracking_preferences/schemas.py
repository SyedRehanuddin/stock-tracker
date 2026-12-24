"""Exact bounded input and allowlisted non-live mutation receipts."""
import re
from typing import Literal
from uuid import UUID

from pydantic import Field, StrictBool, field_validator

from ..observations.tracking import MAX_SEQUENCE
from ..tracking_reads.schemas import Contract, Money, Preview


class TargetMoney(Money):
    currency: Literal['INR']  # Explicit currency, never inferred from a number.

    @field_validator('amount', mode='before', json_schema_input_type=str)
    @classmethod
    def exact_decimal_string(cls, value):
        if not isinstance(value, str) or not re.fullmatch(r'(?:0|[1-9][0-9]{0,12})(?:\.[0-9]{1,6})?', value):
            raise ValueError('Exact bounded INR decimal string required.')
        return value


class PreferenceInput(Contract):
    target_price: TargetMoney | None
    restock_enabled: StrictBool


class PreferenceReceipt(Preview):
    subscription_id: UUID
    stream_id: UUID
    revision: UUID
    target_price: Money | None
    restock_enabled: StrictBool
    baseline_sequence: int = Field(ge=0, le=MAX_SEQUENCE)
    origin: Literal['OFFLINE_FIXTURE'] = 'OFFLINE_FIXTURE'
    delivery_allowed: Literal[False] = False
