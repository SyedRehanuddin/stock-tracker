"""Persist classified shared events inside the existing observation transaction."""
from sqlalchemy.dialects.postgresql import insert
from ..database.models import StockEvent
from .classifier import classify
from .types import ObservationEvidence
from ..notifications.storage import capture_recipients,enqueue_snapshot


def evidence(row):
    if row is None:return None
    return ObservationEvidence(product_id=row.product_id,id=row.id,sequence=row.mock_sequence,
        availability=row.availability,observed_at=row.observed_at,error_code=row.error_code,
        simulated=row.simulated,provider_id=row.provider_id)


def record_restock(session,previous,current):
    kind=classify(evidence(previous),evidence(current))
    if kind is None:return None
    statement=insert(StockEvent).values(product_id=current.product_id,event_type=kind,
        triggering_observation_id=current.id,previous_observation_id=previous.id,
        triggering_sequence=current.mock_sequence,previous_sequence=previous.mock_sequence,
        simulated=True).on_conflict_do_nothing(constraint='uq_stock_events_trigger').returning(StockEvent.id)
    # Only this specific duplicate is harmless; other failures abort the caller's transaction.
    event_id=session.scalar(statement)
    if event_id is not None:
        enqueue_snapshot(session,event_id,capture_recipients(session,current.product_id))
    return event_id
