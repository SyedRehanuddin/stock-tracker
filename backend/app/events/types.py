"""Pure saved evidence and the only supported event kind."""
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from uuid import UUID
from ..providers.models import Availability,ErrorCode


class EventType(StrEnum):
    RESTOCK='RESTOCK'


@dataclass(frozen=True)
class ObservationEvidence:
    product_id: UUID # Canonical UUID includes exact identity and offer context.
    id: UUID
    sequence: int
    availability: Availability
    observed_at: datetime | None
    error_code: ErrorCode | None
    simulated: bool
    provider_id: str='mock-stock'
