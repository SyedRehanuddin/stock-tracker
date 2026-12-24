"""Safe shared event responses, separate from any delivery/recipient status."""
from datetime import datetime
from typing import Literal
from uuid import UUID
from pydantic import BaseModel,ConfigDict
from .types import EventType


class EventResponse(BaseModel):
    model_config=ConfigDict(from_attributes=True)
    id: UUID
    product_id: UUID
    event_type: EventType
    triggering_observation_id: UUID
    previous_observation_id: UUID
    triggering_sequence: int
    previous_sequence: int
    simulated: Literal[True]
    created_at: datetime


class EventsResponse(BaseModel):
    items: list[EventResponse]
    next_cursor: str | None
