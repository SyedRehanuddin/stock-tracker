"""Internal authenticated read service, deliberately not registered as an API."""
from uuid import UUID

from sqlalchemy import and_, case, func, select, text

from ..auth.service import AuthFailure
from ..database.models import ObservationStream, StockCheckAttempt
from ..database.session import build_session_factory, session_scope
from ..real_checks.models import RealCheckJob
from ..watchlist.service import WatchlistService, not_found
from .price_history import (
    EvidenceOrigin, PrivateNativeOrigin, PriceHistoryDataError, history_scope, project_history, validate_bounds,
)


class PriceHistoryReader:
    def __init__(self, auth):
        self.auth = auth

    def history(self, token, subscription_id: UUID, stream_id: UUID, *, origin: EvidenceOrigin,
                limit: int = 50, after_sequence: int = 0, through_sequence: int | None = None,
                max_snapshot_rows: int | None = None):
        with session_scope(build_session_factory(self.auth.engine)) as session:
            # No writes, row locks, provider execution or grant changes in this read boundary.
            session.execute(text('SET TRANSACTION READ ONLY'))
            if max_snapshot_rows is not None:
                if type(max_snapshot_rows) is not int or not 1 <= max_snapshot_rows <= 500:
                    raise AuthFailure(422, 'Invalid price-history work limit.')
                session.execute(text("SET LOCAL statement_timeout = '3s'"))
            principal = self.auth.authenticate_in_session(session, token)
            _, product = WatchlistService._owned(session, principal.account.id, subscription_id)
            stream = session.scalar(select(ObservationStream).where(
                ObservationStream.id == stream_id, ObservationStream.product_id == product.id))
            if stream is None:
                raise not_found()
            if not isinstance(origin, (EvidenceOrigin,PrivateNativeOrigin)):
                raise AuthFailure(422, 'Invalid price-history evidence origin.')
            native=origin == PrivateNativeOrigin.NATIVE_HTTPS
            if native:
                from ..real_checks.one_shot_models import ClairOneShotAuthorization as Authorization
                if max_snapshot_rows is None:
                    raise AuthFailure(422,'Private history requires an explicit work limit.')
                if through_sequence is not None:
                    try: validate_bounds(limit,after_sequence,through_sequence)
                    except ValueError: raise AuthFailure(422,'Invalid price-history bounds.') from None
                # Bound the stream BEFORE the owner/provenance aggregate join.
                # A valid earlier snapshot can be selected for larger streams.
                probe=select(StockCheckAttempt.id).where(StockCheckAttempt.stream_id==stream.id)
                if through_sequence is not None:probe=probe.where(StockCheckAttempt.stream_sequence<=through_sequence)
                if len(session.scalars(probe.order_by(StockCheckAttempt.stream_sequence).limit(max_snapshot_rows+1)).all())>max_snapshot_rows:
                    raise AuthFailure(413,'Snapshot exceeds the private history work limit.')
                high_water=session.scalar(select(func.max(StockCheckAttempt.stream_sequence))
                    .join(RealCheckJob,StockCheckAttempt.real_job_id==RealCheckJob.id)
                    .join(Authorization,Authorization.job_id==RealCheckJob.id).where(
                        StockCheckAttempt.stream_id==stream.id,RealCheckJob.kind=='PROVIDER_EXECUTION',
                        RealCheckJob.source_origin=='NATIVE_HTTPS',Authorization.owner_id==principal.account.id,
                        Authorization.subscription_id==subscription_id,Authorization.consented_at.is_not(None),
                        StockCheckAttempt.stream_sequence<=through_sequence if through_sequence is not None else True)) or 0
            else:
                high_water = session.scalar(select(func.max(StockCheckAttempt.stream_sequence)).where(
                    StockCheckAttempt.stream_id == stream.id)) or 0
            through = high_water if through_sequence is None else through_sequence
            try:
                validate_bounds(limit, after_sequence, through)
                if through > high_water:
                    raise ValueError()
            except ValueError:
                raise AuthFailure(422, 'Invalid price-history bounds.') from None
            if max_snapshot_rows is not None:
                # Bound ALL provenance cohorts before the joined projection. The
                # existing (stream_id, stream_sequence) index bounds this probe.
                probe = session.scalars(select(StockCheckAttempt.id).where(
                    StockCheckAttempt.stream_id == stream.id, StockCheckAttempt.stream_sequence <= through)
                    .order_by(StockCheckAttempt.stream_sequence).limit(max_snapshot_rows + 1)).all()
                if len(probe) > max_snapshot_rows:
                    raise AuthFailure(413, 'Snapshot exceeds the tracking read limit; select an earlier through_sequence.')
            cohort=case((and_(RealCheckJob.kind=='PROVIDER_EXECUTION',RealCheckJob.source_origin=='NATIVE_HTTPS'),
                'NATIVE_HTTPS'),else_=RealCheckJob.kind) if native else RealCheckJob.kind
            query = select(StockCheckAttempt, cohort).outerjoin(
                RealCheckJob, StockCheckAttempt.real_job_id == RealCheckJob.id).where(
                    StockCheckAttempt.stream_id == stream.id, StockCheckAttempt.stream_sequence <= through)
            if native:
                query=query.join(Authorization,Authorization.job_id==RealCheckJob.id).where(
                    RealCheckJob.kind=='PROVIDER_EXECUTION',RealCheckJob.source_origin=='NATIVE_HTTPS',
                    Authorization.owner_id==principal.account.id,Authorization.subscription_id==subscription_id,
                    Authorization.consented_at.is_not(None))
            elif origin == EvidenceOrigin.OFFLINE_FIXTURE:
                query = query.where(RealCheckJob.kind == 'OFFLINE_EXECUTION')
            else:
                query = query.where(StockCheckAttempt.real_job_id.is_(None))
            rows = session.execute(query.order_by(StockCheckAttempt.stream_sequence).execution_options(yield_per=100))
            try:
                result = project_history(history_scope(product, stream, origin), product, stream, rows,
                    through_sequence=through, after_sequence=after_sequence, limit=limit)
            except PriceHistoryDataError:
                raise AuthFailure(503, 'Price history is temporarily unavailable.') from None
            finally:
                rows.close()
            # READ COMMITTED: recheck current revocation/disable/unsubscribe, not a stale auth snapshot.
            principal = self.auth.authenticate_in_session(session, token)
            WatchlistService._owned(session, principal.account.id, subscription_id)
            return result
