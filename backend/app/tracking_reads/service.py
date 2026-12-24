"""Read-only owner boundary, bounded SQL and R5A projection; no dispatch/writes."""
import base64
from contextlib import contextmanager
import re

from sqlalchemy import select, text, tuple_

from ..auth.service import AuthFailure
from ..database.models import ObservationStream, StockCheckAttempt
from ..database.session import build_session_factory, session_scope
from ..events.cursor import encode_cursor
from ..events.tracking_models import TrackingAlertDecision, TrackingAlertPreference
from ..observations.price_history import EvidenceOrigin, GapReason, history_scope, matches_origin
from ..observations.price_reader import PriceHistoryReader
from ..observations.tracking import restore_observation
from ..real_checks.models import RealCheckJob
from ..watchlist.service import WatchlistService, not_found
from .projection import bounded_response, extrema_response, money, point_response, scope_response, summary_response
from .schemas import DecisionsResponse, DecisionResponse, HistoryResponse, PreferencesResponse, StreamCursor, StreamsResponse

MAX_SNAPSHOT_ROWS = 500


class TrackingReadService:
    def __init__(self, auth, *, preview_allowed=False):
        self.auth = auth
        self.preview_allowed = preview_allowed
        self.prices = PriceHistoryReader(auth)

    @contextmanager
    def _owned(self, token, subscription_id):
        with session_scope(build_session_factory(self.auth.engine)) as session:
            session.execute(text('SET TRANSACTION READ ONLY'))
            session.execute(text("SET LOCAL statement_timeout = '3s'"))
            principal = self.auth.authenticate_in_session(session, token)
            subscription, product = WatchlistService._owned(session, principal.account.id, subscription_id)
            if self.preview_allowed is not True:
                raise not_found()
            yield session, subscription, product
            # READ COMMITTED and fresh authentication/ownership after projection.
            principal = self.auth.authenticate_in_session(session, token)
            WatchlistService._owned(session, principal.account.id, subscription_id)

    @staticmethod
    def _stream(session, product, stream_id, origin):
        stream = session.scalar(select(ObservationStream).where(
            ObservationStream.id == stream_id, ObservationStream.product_id == product.id))
        if stream is None:
            raise not_found()
        try:
            scope = history_scope(product, stream, origin)
        except ValueError:
            raise AuthFailure(503, 'Tracking evidence is temporarily unavailable.') from None
        return stream, scope

    def streams(self, token, subscription_id, *, origin, limit=20, cursor=None):
        if type(limit) is not int or not 1 <= limit <= 50:
            raise AuthFailure(422, 'Invalid stream page.')
        with self._owned(token, subscription_id) as (session, subscription, product):
            query = select(ObservationStream).where(ObservationStream.product_id == product.id)
            columns = (ObservationStream.provider_id, ObservationStream.tracking_context,
                       ObservationStream.offer_key, ObservationStream.baseline_version)
            if cursor is not None:
                try:
                    if not isinstance(cursor, str) or not 1 <= len(cursor) <= 1024 or not re.fullmatch(r'[A-Za-z0-9_-]+', cursor):
                        raise ValueError()
                    raw = base64.b64decode(cursor + '=' * ((-len(cursor)) % 4), altchars=b'-_', validate=True)
                    position = StreamCursor.model_validate_json(raw, strict=True)
                    if position.product_id != product.id:
                        raise ValueError()
                except ValueError:
                    raise AuthFailure(422, 'Invalid stream page.') from None
                query = query.where(tuple_(*columns) > tuple_(position.provider, position.context, position.offer, position.baseline))
            # Uses the existing unique product/provider/context/offer/baseline index.
            rows = session.scalars(query.order_by(*columns).limit(limit + 1)).all()
            items = []
            for row in rows[:limit]:
                try:
                    scope = history_scope(product, row, origin)
                except ValueError:
                    raise AuthFailure(503, 'Tracking evidence is temporarily unavailable.') from None
                items.append(scope_response(scope))
            next_cursor = None
            if len(rows) > limit:
                last = rows[limit - 1]
                next_cursor = encode_cursor(StreamCursor(product_id=product.id, provider=last.provider_id,
                    context=last.tracking_context, offer=last.offer_key, baseline=last.baseline_version))
            response = bounded_response(StreamsResponse(items=items, next_cursor=next_cursor))
        return response

    def history(self, token, subscription_id, stream_id, *, origin, limit=50, after_sequence=0, through_sequence=None):
        with self._owned(token, subscription_id) as (session, subscription, product):
            self._stream(session, product, stream_id, origin)
            history = self.prices.history(token, subscription_id, stream_id, origin=origin, limit=limit,
                after_sequence=after_sequence, through_sequence=through_sequence, max_snapshot_rows=MAX_SNAPSHOT_ROWS)
            response = bounded_response(HistoryResponse(scope=scope_response(history.scope),
                items=[point_response(point) for point in history.points], extrema=extrema_response(history.extrema),
                snapshot_sequence=history.snapshot_sequence, next_sequence=history.next_sequence))
        return response

    def summary(self, token, subscription_id, stream_id, *, origin):
        with self._owned(token, subscription_id) as (session, subscription, product):
            stream, scope = self._stream(session, product, stream_id, origin)
            history = self.prices.history(token, subscription_id, stream_id, origin=origin,
                limit=1, max_snapshot_rows=MAX_SNAPSHOT_ROWS)
            evidence = None
            if history.latest_point is not None and history.latest_point.gap_reason != GapReason.INVALID_EVIDENCE:
                row = session.get(StockCheckAttempt, history.latest_point.observation_id)
                kind = session.scalar(select(RealCheckJob.kind).where(RealCheckJob.id == row.real_job_id)) if row.real_job_id else None
                try:
                    if not matches_origin(row, kind, origin):
                        raise ValueError()
                    evidence = restore_observation(row, stream, product)
                except ValueError:
                    raise AuthFailure(503, 'Tracking evidence is temporarily unavailable.') from None
            response = summary_response(history, evidence)
        return response

    def preferences(self, token, subscription_id, stream_id, *, origin):
        with self._owned(token, subscription_id) as (session, subscription, product):
            _, scope = self._stream(session, product, stream_id, origin)
            row = session.get(TrackingAlertPreference, (subscription.id, stream_id))
            from ..providers import Price
            target = Price(row.target_price_inr, 'INR', False) if row and row.target_price_inr is not None else None
            response = bounded_response(PreferencesResponse(scope=scope_response(scope), configured=row is not None,
                target_price=money(target), restock_enabled=row.restock_enabled if row else False,
                baseline_sequence=row.baseline_sequence if row else None))
        return response

    def decisions(self, token, subscription_id, stream_id, *, origin, limit=50, after_sequence=0, through_sequence=None):
        with self._owned(token, subscription_id) as (session, subscription, product):
            _, scope = self._stream(session, product, stream_id, origin)
            history = self.prices.history(token, subscription_id, stream_id, origin=origin,
                limit=limit, after_sequence=after_sequence, through_sequence=through_sequence, max_snapshot_rows=MAX_SNAPSHOT_ROWS)
            rows = []
            if origin == EvidenceOrigin.OFFLINE_FIXTURE:
                # At most 500 IDs; the decision identity's subscription/stream/
                # observation unique index provides bounded per-evidence lookups.
                ids = session.scalars(select(StockCheckAttempt.id).join(RealCheckJob,
                    RealCheckJob.id == StockCheckAttempt.real_job_id).where(
                    RealCheckJob.kind == 'OFFLINE_EXECUTION', StockCheckAttempt.stream_id == stream_id,
                    StockCheckAttempt.stream_sequence > after_sequence,
                    StockCheckAttempt.stream_sequence <= history.snapshot_sequence)
                    .order_by(StockCheckAttempt.stream_sequence).limit(MAX_SNAPSHOT_ROWS)).all()
                rows = session.scalars(select(TrackingAlertDecision).where(
                    TrackingAlertDecision.recipient_id == subscription.user_id,
                    TrackingAlertDecision.source_subscription_id == subscription.id,
                    TrackingAlertDecision.stream_id == stream_id,
                    TrackingAlertDecision.triggering_observation_id.in_(ids))
                    .order_by(TrackingAlertDecision.triggering_sequence).limit(limit + 1)).all()
            items = []
            from ..providers import Price
            for row in rows[:limit]:
                if row.origin != 'OFFLINE_FIXTURE' or row.delivery_allowed:
                    raise AuthFailure(503, 'Offline decision evidence is inconsistent.')
                target = Price(row.target_price_inr, 'INR', False) if row.target_price_inr is not None else None
                items.append(DecisionResponse(id=row.id, kind=row.kind, triggering_sequence=row.triggering_sequence,
                    previous_sequence=row.previous_sequence, target_price=money(target), created_at=row.created_at))
            response = bounded_response(DecisionsResponse(scope=scope_response(scope), items=items,
                snapshot_sequence=history.snapshot_sequence,
                next_sequence=rows[limit - 1].triggering_sequence if len(rows) > limit else None))
        return response
