"""Conservative adjacent-observation policy; no database, clock or side effects."""
from datetime import datetime
from uuid import UUID
from ..providers.models import Availability
from .types import EventType,ObservationEvidence


def confirmed(row,availability):
    return (isinstance(row,ObservationEvidence) and isinstance(row.product_id,UUID)
        and isinstance(row.id,UUID) and type(row.sequence) is int and 1<=row.sequence<=9223372036854775807
        and row.simulated is True and row.provider_id=='mock-stock' and row.availability==availability
        and row.error_code is None and isinstance(row.observed_at,datetime) and row.observed_at.utcoffset() is not None)


def classify(previous: ObservationEvidence | None,current: ObservationEvidence) -> EventType | None:
    if not confirmed(previous,Availability.UNAVAILABLE) or not confirmed(current,Availability.AVAILABLE):return None
    if previous.product_id!=current.product_id or previous.id==current.id or current.sequence!=previous.sequence+1:return None
    return EventType.RESTOCK
