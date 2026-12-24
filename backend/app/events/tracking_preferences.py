"""Internal authenticated context preferences; no public route or UI activation."""
from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import func, select

from ..auth.service import AuthFailure
from ..database.models import ObservationStream, Product, StockCheckAttempt
from ..database.session import build_session_factory, session_scope
from ..notifications.coordination import coordinate
from ..observations.price_history import EvidenceOrigin, history_scope
from ..providers import Price
from ..watchlist.service import WatchlistService, not_found
from .tracking_models import TrackingAlertPreference
from .tracking_policy import validate_target


@dataclass(frozen=True)
class PreferenceRevision:
    revision: UUID
    baseline_sequence: int
    target_price_inr: Decimal | None
    restock_enabled: bool


class TrackingAlertPreferences:
    def __init__(self, auth):
        self.auth = auth

    def configure(self, token, subscription_id: UUID, stream_id: UUID, *,
                  target: Price | None, restock_enabled: bool) -> PreferenceRevision:
        with session_scope(build_session_factory(self.auth.engine)) as session:
            coordinate(session)
            principal = self.auth.authenticate_in_session(session, token, lock=True)
            subscription, product = WatchlistService._owned(session, principal.account.id, subscription_id)
            session.scalar(select(Product.id).where(Product.id == product.id).with_for_update())
            stream = session.scalar(select(ObservationStream).where(
                ObservationStream.id == stream_id, ObservationStream.product_id == product.id))
            if stream is None:
                raise not_found()
            try:
                history_scope(product, stream, EvidenceOrigin.OFFLINE_FIXTURE)
                validate_target(target)
                if type(restock_enabled) is not bool:
                    raise ValueError()
            except ValueError:
                raise AuthFailure(422, 'Invalid context-bound tracking alert preference.') from None
            row = session.get(TrackingAlertPreference, (subscription.id, stream.id))
            amount = target.amount if target is not None else None
            if row is None or row.target_price_inr != amount or row.restock_enabled != restock_enabled:
                now = session.scalar(select(func.clock_timestamp()))
                if row is None:
                    row = TrackingAlertPreference(subscription_id=subscription.id, stream_id=stream.id,
                        recipient_id=principal.account.id, product_id=product.id, created_at=now)
                    session.add(row)
                row.updated_at, row.revision = now, uuid4()
                row.target_price_inr, row.restock_enabled = amount, restock_enabled
                row.baseline_sequence = session.scalar(select(func.max(StockCheckAttempt.stream_sequence))
                    .where(StockCheckAttempt.stream_id == stream.id)) or 0
                session.flush()
            # Locks protect revocation/disable/unsubscribe; time can still pass
            # while waiting for coordination/product locks. Recheck DB expiry
            # before committing either a changed preference or an idempotent read.
            self.auth.authenticate_in_session(session, token, lock=True)
            return PreferenceRevision(row.revision, row.baseline_sequence, row.target_price_inr, row.restock_enabled)
