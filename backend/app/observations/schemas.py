"""Safe saved observations; latest never means live or fresh."""
from datetime import datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID
from pydantic import BaseModel,Field
from ..providers.models import Availability,ErrorCode


class SavedError(BaseModel):
    code: ErrorCode
    message: str
    retryable: bool


class SavedPrice(BaseModel):
    amount: Decimal=Field(ge=0,allow_inf_nan=False)
    currency: str=Field(pattern=r'^[A-Z]{3}$')
    simulated: Literal[True]=True


class Observation(BaseModel):
    id: UUID
    sequence: int | None
    provider_id: Literal['mock-stock']='mock-stock'
    simulated: Literal[True]=True
    availability: Availability
    check_started_at: datetime
    check_completed_at: datetime
    observed_at: datetime | None
    error: SavedError | None
    price: SavedPrice | None


class LatestResponse(BaseModel):
    check: Observation | None


class HistoryResponse(BaseModel):
    items: list[Observation]
    next_cursor: str | None
