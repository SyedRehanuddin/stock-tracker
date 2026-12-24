"""Bounded private Clair preference/decision projections; never delivery work."""
from typing import Literal
from uuid import UUID

from pydantic import Field
from sqlalchemy import select

from ..auth.service import AuthFailure
from ..database.models import StockCheckAttempt
from ..events.tracking_models import TrackingAlertDecision, TrackingAlertPreference
from ..events.tracking_preferences import TrackingAlertPreferences
from ..observations.price_history import PrivateNativeOrigin
from ..observations.tracking import MAX_SEQUENCE
from ..providers import Price
from ..tracking_reads.projection import bounded_response, money
from ..tracking_reads.schemas import Contract, DecisionResponse, Money
from ..tracking_reads.service import TrackingReadService
from ..watchlist.service import not_found
from .models import RealCheckJob
from .one_shot_models import ClairOneShotAuthorization as Authorization


class NativeAlertContext(Contract):
    subscription_id: UUID
    stream_id: UUID
    asin: str = Field(pattern=r'^[A-Z0-9]{10}$')
    pin: str = Field(pattern=r'^[1-9][0-9]{5}$')
    baseline: Literal['clair-pin-provider-receipt-v1']
    source_origin: Literal['NATIVE_HTTPS'] = 'NATIVE_HTTPS'
    automatic_monitoring: Literal[False] = False
    delivery_allowed: Literal[False] = False
    notice: Literal['Private alert eligibility only; monitoring and external delivery remain disabled.'] = 'Private alert eligibility only; monitoring and external delivery remain disabled.'


class NativePreferences(NativeAlertContext):
    configured: bool
    revision: UUID | None
    baseline_sequence: int | None = Field(ge=0, le=MAX_SEQUENCE)
    target_price: Money | None
    restock_enabled: bool


class NativePreferenceReceipt(NativePreferences):
    configured: Literal[True] = True
    revision: UUID
    baseline_sequence: int = Field(ge=0, le=MAX_SEQUENCE)


class NativeDecision(DecisionResponse):
    origin: Literal['NATIVE_HTTPS'] = 'NATIVE_HTTPS'


class NativeDecisions(NativeAlertContext):
    items: list[NativeDecision] = Field(max_length=100)
    snapshot_sequence: int = Field(ge=0, le=MAX_SEQUENCE)
    next_sequence: int | None = Field(ge=1, le=MAX_SEQUENCE)


class NativeAlerts(TrackingReadService):
    """Uses existing owner/session revalidation, preferences and history bounds."""
    def __init__(self, auth):
        super().__init__(auth, preview_allowed=True)

    def _context(self, session, subscription, product, stream_id):
        stream, scope = self._stream(session, product, stream_id, PrivateNativeOrigin.NATIVE_HTTPS)
        if (scope.provider_id != 'clair' or scope.context.tracking.pin is None
                or scope.baseline_version != 'clair-pin-provider-receipt-v1'):
            raise not_found()
        return dict(subscription_id=subscription.id, stream_id=stream.id, asin=scope.identity.product_id,
                    pin=scope.context.tracking.pin, baseline=scope.baseline_version)

    def preferences(self, token, subscription_id, stream_id):
        with self._owned(token, subscription_id) as (session, subscription, product):
            context = self._context(session, subscription, product, stream_id)
            row = session.get(TrackingAlertPreference, (subscription.id, stream_id))
            target = Price(row.target_price_inr, 'INR', False) if row and row.target_price_inr is not None else None
            result = NativePreferences(**context, configured=row is not None,
                revision=row.revision if row else None, baseline_sequence=row.baseline_sequence if row else None,
                target_price=money(target), restock_enabled=row.restock_enabled if row else False)
        return bounded_response(result)

    def configure(self, token, subscription_id, stream_id, data):
        # Preflight limits this private contract to the immutable Clair/PIN
        # context. The existing write service revalidates ownership and expiry
        # under coordination/product locks before committing the revision.
        with self._owned(token, subscription_id) as (session, subscription, product):
            context = self._context(session, subscription, product, stream_id)
        target = Price(data.target_price.amount, 'INR', False) if data.target_price else None
        saved = TrackingAlertPreferences(self.auth).configure(token, subscription_id, stream_id,
            target=target, restock_enabled=data.restock_enabled)
        return bounded_response(NativePreferenceReceipt(**context, revision=saved.revision,
            baseline_sequence=saved.baseline_sequence, target_price=money(target), restock_enabled=saved.restock_enabled))

    def decisions(self, token, subscription_id, stream_id, *, limit=50, after_sequence=0, through_sequence=None):
        with self._owned(token, subscription_id) as (session, subscription, product):
            context = self._context(session, subscription, product, stream_id)
            history = self.prices.history(token, subscription_id, stream_id,
                origin=PrivateNativeOrigin.NATIVE_HTTPS, limit=limit, after_sequence=after_sequence,
                through_sequence=through_sequence, max_snapshot_rows=500)
            # Identical owner/consent/provenance joins to native receipt history.
            # The probe above caps ALL stream observations before these joins.
            ids = session.scalars(select(StockCheckAttempt.id)
                .join(RealCheckJob, StockCheckAttempt.real_job_id == RealCheckJob.id)
                .join(Authorization, Authorization.job_id == RealCheckJob.id).where(
                    StockCheckAttempt.stream_id == stream_id,
                    StockCheckAttempt.stream_sequence > after_sequence,
                    StockCheckAttempt.stream_sequence <= history.snapshot_sequence,
                    RealCheckJob.kind == 'PROVIDER_EXECUTION', RealCheckJob.source_origin == 'NATIVE_HTTPS',
                    Authorization.owner_id == subscription.user_id, Authorization.subscription_id == subscription.id,
                    Authorization.consented_at.is_not(None))
                .order_by(StockCheckAttempt.stream_sequence).limit(500)).all()
            # Reuse the existing (subscription, stream, observation) unique index;
            # an earlier snapshot cannot force a scan of all future decisions.
            rows = session.scalars(select(TrackingAlertDecision).where(
                    TrackingAlertDecision.recipient_id == subscription.user_id,
                    TrackingAlertDecision.subscription_id == subscription.id,
                    TrackingAlertDecision.source_subscription_id == subscription.id,
                    TrackingAlertDecision.stream_id == stream_id,
                    TrackingAlertDecision.triggering_observation_id.in_(ids))
                .order_by(TrackingAlertDecision.triggering_sequence).limit(limit + 1)).all()
            items = []
            for row in rows[:limit]:
                if row.origin != 'NATIVE_HTTPS' or row.delivery_allowed:
                    raise AuthFailure(503, 'Private alert evidence is inconsistent.')
                target = Price(row.target_price_inr, 'INR', False) if row.target_price_inr is not None else None
                items.append(NativeDecision(id=row.id, kind=row.kind, triggering_sequence=row.triggering_sequence,
                    previous_sequence=row.previous_sequence, target_price=money(target), created_at=row.created_at))
            result = NativeDecisions(**context, items=items, snapshot_sequence=history.snapshot_sequence,
                next_sequence=rows[limit - 1].triggering_sequence if len(rows) > limit else None)
        return bounded_response(result)
