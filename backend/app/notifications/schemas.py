"""Minimal recipient-owned internal history fields; no contact or delivery claims."""
from datetime import datetime
from typing import Literal
from uuid import UUID
from pydantic import BaseModel,ConfigDict
from ..database.models import DeliveryState


class NotificationItem(BaseModel):
    model_config=ConfigDict(from_attributes=True)
    id: UUID
    event_id: UUID
    product_id: UUID
    channel: Literal['INTERNAL']
    state: DeliveryState
    created_at: datetime
    eligible_now: bool


class NotificationsResponse(BaseModel):
    items: list[NotificationItem]
