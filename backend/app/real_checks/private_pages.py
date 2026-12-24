"""Private native keyset browsing. No provider I/O, writes, or public registration."""
import base64
import hashlib
import hmac
import json
import re
import time
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, ValidationError
from sqlalchemy import String, and_, func, select, text, true
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import aliased

from ..auth.service import AuthFailure
from ..database.models import StockCheckAttempt
from ..database.session import DatabaseOperationError
from ..events.tracking_models import TrackingAlertDecision
from ..observations.price_history import PrivateNativeOrigin, project_history
from ..observations.tracking import MAX_SEQUENCE
from ..providers import Price
from ..tracking_reads.projection import bounded_response, money, point_response
from ..tracking_reads.schemas import Contract, Money, PointResponse
from .models import RealCheckJob
from .one_shot_models import ClairOneShotAuthorization as Authorization
from .private_alerts import NativeAlertContext, NativeAlerts, NativeDecision


def invalid_page():
    return AuthFailure(422, 'Invalid or expired private page.')


def _key(token, server_key):
    # A bearer holder must not be able to mint or extend their own cursor.
    # Reuse the server-owned browser key with a distinct cryptographic purpose.
    if type(server_key) is not bytes or len(server_key) < 32:
        raise AuthFailure(503, 'Private browsing signing is unavailable.')
    return hmac.digest(server_key, b'stocktracker/private-pages/v1\0' + token.encode('utf-8'), 'sha256')


def _pack(value):
    return base64.urlsafe_b64encode(value).rstrip(b'=').decode('ascii')


def encode_page_cursor(token, binding, payload, *, server_key):
    raw = json.dumps({'v': 1, 'binding': hashlib.sha256(binding.encode()).hexdigest(), **payload},
                     separators=(',', ':'), sort_keys=True).encode('ascii')
    value = _pack(raw + hmac.digest(_key(token, server_key), raw, 'sha256'))
    if len(value) > 4096:
        raise AuthFailure(503, 'Private snapshot exceeds its safe size limit.')
    return value


def decode_page_cursor(token, binding, value, *, server_key, now=None):
    try:
        if not isinstance(value, str) or not 1 <= len(value) <= 4096 or not re.fullmatch(r'[A-Za-z0-9_-]+', value):
            raise ValueError()
        decoded = base64.b64decode(value + '='*((-len(value)) % 4), altchars=b'-_', validate=True)
        if _pack(decoded) != value or len(decoded) <= 32:
            raise ValueError()
        raw, signature = decoded[:-32], decoded[-32:]
        if not hmac.compare_digest(signature, hmac.digest(_key(token, server_key), raw, 'sha256')):
            raise ValueError()
        data = json.loads(raw)
        if (set(data) != {'v', 'binding', 'sequence', 'anchor', 'direction', 'expires', 'visibility'}
                or type(data['v']) is not int or data.pop('v') != 1
                or data.pop('binding') != hashlib.sha256(binding.encode()).hexdigest()
                or type(data['sequence']) is not int or not 0 <= data['sequence'] <= MAX_SEQUENCE
                or type(data['anchor']) is not int or not 0 <= data['anchor'] <= MAX_SEQUENCE
                or data['direction'] not in ('older', 'newer')
                or type(data['expires']) is not int or data['expires'] <= (time.time() if now is None else now)
                or not isinstance(data['visibility'], str) or len(data['visibility']) > 2048
                or not re.fullmatch(r'[0-9]+:[0-9]+:(?:[0-9]+(?:,[0-9]+)*)?', data['visibility'])):
            raise ValueError()
        return data
    except (ValueError, TypeError, KeyError, RecursionError, UnicodeError):
        raise invalid_page() from None


def page_parameters(request, *, history):
    if len(request.scope.get('query_string', b'')) > 4608:
        raise invalid_page()
    params = request.query_params
    allowed = {'limit', 'cursor', 'stream_id'} if history else {'limit', 'cursor'}
    if set(params) - allowed or len(params.multi_items()) != len(params):
        raise invalid_page()
    limit = params.get('limit', '100')
    cursor = params.get('cursor')
    if (not re.fullmatch(r'(?:[1-9][0-9]?|100)', limit)
            or cursor is not None and (not 1 <= len(cursor) <= 4096 or not re.fullmatch(r'[A-Za-z0-9_-]+', cursor))):
        raise invalid_page()
    return int(limit), cursor


class SnapshotExtrema(Contract):
    lowest: Money | None
    highest: Money | None
    price_count: int = Field(ge=0, le=MAX_SEQUENCE)
    observation_count: int = Field(ge=0, le=MAX_SEQUENCE)


class NativeHistoryPage(Contract):
    source_origin: Literal['NATIVE_HTTPS'] = 'NATIVE_HTTPS'
    automatic_monitoring: Literal[False] = False
    notice: Literal['Private saved provider receipts; not continuous monitoring or independently verified source freshness.'] = 'Private saved provider receipts; not continuous monitoring or independently verified source freshness.'
    stream_id: UUID
    asin: str = Field(pattern=r'^[A-Z0-9]{10}$')
    pin: str = Field(pattern=r'^[1-9][0-9]{5}$')
    baseline: Literal['clair-pin-provider-receipt-v1']
    items: list[PointResponse] = Field(max_length=100)
    extrema: SnapshotExtrema
    latest_point: PointResponse | None
    last_successful_point: PointResponse | None
    last_successful_price_point: PointResponse | None
    snapshot_sequence: int = Field(ge=0, le=MAX_SEQUENCE)
    snapshot_expires_at: AwareDatetime
    next_cursor: str | None = Field(max_length=4096)
    previous_cursor: str | None = Field(max_length=4096)


class NativeDecisionPage(NativeAlertContext):
    items: list[NativeDecision] = Field(max_length=100)
    snapshot_sequence: int = Field(ge=0, le=MAX_SEQUENCE)
    snapshot_expires_at: AwareDatetime
    next_cursor: str | None = Field(max_length=4096)
    previous_cursor: str | None = Field(max_length=4096)


def _visible(table):
    # Map the stored 32-bit xmin to the current epoch before testing an xid8
    # snapshot. Frozen tuples (xmin 2) predate every live browsing snapshot.
    # Using the *current* epoch also handles a wrap during the 15-minute TTL.
    xmin = f'{table}.xmin::text::bigint'
    xmax = 'pg_snapshot_xmax(pg_current_snapshot())::text::bigint'
    xid = f'({xmax} - mod({xmax},4294967296) + {xmin} - CASE WHEN {xmin} > mod({xmax},4294967296) THEN 4294967296 ELSE 0 END)'
    return text(f'({xmin} = 2 OR pg_visible_in_snapshot(({xid})::text::xid8, CAST(:visibility AS pg_snapshot)))')


class NativePages(NativeAlerts):
    """SQL aggregates + <=101 page rows + <=3 summary rows; no history ORM scan.

    The deployed R2 checks/FKs establish restore_observation's identity, PIN,
    enum, metadata, currency, price-pair and outcome validity. Remaining
    unconstrained checks are included in _stats (including Python whitespace).
    project_history independently validates selected saved evidence again.
    """

    def __init__(self, auth, *, cursor_key):
        _key('', cursor_key)  # Fail closed even for an empty first page.
        super().__init__(auth)
        self._cursor_key = cursor_key

    @staticmethod
    def _query(subscription, stream_id, visibility):
        # Drive receipt browsing from the stream/sequence index. Identity-only
        # limited lookups prevent stale estimates from choosing a stream-wide
        # scan for each job/authorization. Eligibility remains outside them.
        job = select(RealCheckJob.kind, RealCheckJob.source_origin).where(
            RealCheckJob.id == StockCheckAttempt.real_job_id,
            _visible('stocktracker.real_check_jobs').bindparams(visibility=visibility)
        ).correlate(StockCheckAttempt).limit(1).lateral('receipt_job')
        owner = select(Authorization.owner_id, Authorization.subscription_id, Authorization.consented_at).where(
            Authorization.job_id == StockCheckAttempt.real_job_id,
            _visible('stocktracker.clair_one_shot_authorizations').bindparams(visibility=visibility)
        ).correlate(StockCheckAttempt).limit(1).lateral('receipt_auth')
        return select(StockCheckAttempt).select_from(StockCheckAttempt).join(job, true()).join(owner, true()).where(
                StockCheckAttempt.stream_id == stream_id,
                job.c.kind == 'PROVIDER_EXECUTION', job.c.source_origin == 'NATIVE_HTTPS',
                owner.c.owner_id == subscription.user_id, owner.c.subscription_id == subscription.id,
                owner.c.consented_at.is_not(None),
                _visible('stocktracker.stock_check_attempts').bindparams(visibility=visibility))

    @staticmethod
    def _binding(principal, subscription, scope, kind, limit):
        return json.dumps([str(principal.account.id), str(principal.session_id), str(subscription.id),
            str(scope.stream_id), scope.identity.product_id, scope.provider_id, scope.context.tracking.pin,
            scope.context.seller_id, scope.context.condition, scope.baseline_version, kind, limit], separators=(',', ':'))

    def _snapshot(self, session, token, subscription, scope, kind, limit, cursor):
        if type(limit) is not int or not 1 <= limit <= 100:
            raise invalid_page()
        principal = self.auth.authenticate_in_session(session, token)
        binding = self._binding(principal, subscription, scope, kind, limit)
        if cursor is not None:
            snapshot = decode_page_cursor(token, binding, cursor, server_key=self._cursor_key)
        else:
            visibility = session.scalar(select(func.pg_current_snapshot().cast(String)))
            if len(visibility) > 2048:
                raise AuthFailure(503, 'Private snapshot exceeds its safe size limit.')
            # A stream sequence is non-null here. Seek the newest authorized
            # visible receipt instead of aggregating every joined receipt.
            high = session.scalar(self._query(subscription, scope.stream_id, visibility).with_only_columns(
                StockCheckAttempt.stream_sequence).order_by(StockCheckAttempt.stream_sequence.desc()).limit(1)) or 0
            snapshot = dict(sequence=high, anchor=0, direction='older',
                expires=int(time.time())+900, visibility=visibility)
        return snapshot, binding

    def _cursors(self, token, binding, snapshot, sequences, low, high):
        if not sequences:
            return None, None
        def encode(anchor, direction):
            return encode_page_cursor(token, binding, dict(snapshot, anchor=anchor, direction=direction), server_key=self._cursor_key)
        return (encode(min(sequences), 'older') if min(sequences) > low else None,
                encode(max(sequences), 'newer') if max(sequences) < high else None)

    @staticmethod
    def _stats(query):
        row = StockCheckAttempt
        # str.strip() whitespace, unlike PostgreSQL's default ASCII-space btrim.
        whitespace = '\t\n\v\f\r\x1c\x1d\x1e\x1f \x85\xa0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000'
        valid = and_(
            row.source_product_name.is_(None) | (func.length(func.btrim(row.source_product_name, whitespace)) > 0),
            row.observed_at.is_(None) | and_(func.isfinite(row.observed_at), row.observed_at >= row.check_started_at))
        known = and_(valid, row.availability != 'UNKNOWN')
        source = query.with_only_columns(row.stream_sequence.label('sequence'), row.price_amount.label('price'),
            valid.label('valid'), known.label('known'), row.check_started_at.label('started'),
            row.check_completed_at.label('completed'),
            func.lag(row.check_started_at).over(order_by=row.stream_sequence).label('previous_started'),
            func.lag(row.check_completed_at).over(order_by=row.stream_sequence).label('previous_completed')).subquery()
        price = and_(source.c.valid, source.c.price.is_not(None))
        bad_order = (~func.isfinite(source.c.started) | ~func.isfinite(source.c.completed)
            | (source.c.started < source.c.previous_started) | (source.c.completed < source.c.previous_completed))
        return select(func.count().label('observation_count'), func.min(source.c.sequence).label('low'),
            func.max(source.c.sequence).label('high'),
            func.count().filter(price).label('price_count'), func.min(source.c.price).filter(price).label('lowest'),
            func.max(source.c.price).filter(price).label('highest'),
            func.max(source.c.sequence).filter(source.c.known).label('successful'),
            func.max(source.c.sequence).filter(and_(source.c.known, price)).label('successful_price'),
            func.count().filter(bad_order).label('bad_order'))

    @staticmethod
    def _project(scope, product, stream, rows, through):
        return project_history(scope, product, stream, ((row, 'NATIVE_HTTPS') for row in rows),
            through_sequence=through, limit=100)

    def history_page(self, token, subscription_id, stream_id, *, limit=100, cursor=None):
        try:
            with self._owned(token, subscription_id) as (session, subscription, product):
                context = self._context(session, subscription, product, stream_id)
                stream, scope = self._stream(session, product, stream_id, PrivateNativeOrigin.NATIVE_HTTPS)
                snapshot, binding = self._snapshot(session, token, subscription, scope, 'history', limit, cursor)
                query = self._query(subscription, stream_id, snapshot['visibility']).where(
                    StockCheckAttempt.stream_sequence <= snapshot['sequence'])
                stats = session.execute(self._stats(query)).one()
                if stats.bad_order:
                    raise ValueError()
                newer = snapshot['direction'] == 'newer'
                bound = (StockCheckAttempt.stream_sequence > snapshot['anchor'] if newer else
                    StockCheckAttempt.stream_sequence < snapshot['anchor'] if snapshot['anchor'] else True)
                order = StockCheckAttempt.stream_sequence.asc() if newer else StockCheckAttempt.stream_sequence.desc()
                rows = list(session.scalars(query.where(bound).order_by(order).limit(limit)))
                rows.sort(key=lambda row: row.stream_sequence)
                page = self._project(scope, product, stream, rows, snapshot['sequence'])
                summary_sequences = {seq for seq in (stats.high, stats.successful, stats.successful_price) if seq is not None}
                summaries = list(session.scalars(query.where(StockCheckAttempt.stream_sequence.in_(summary_sequences))
                    .order_by(StockCheckAttempt.stream_sequence).limit(3))) if summary_sequences else []
                projected = {point.sequence: point_response(point) for point in
                    self._project(scope, product, stream, summaries, snapshot['sequence']).points}
                next_cursor, previous_cursor = self._cursors(token, binding, snapshot,
                    [point.sequence for point in page.points], stats.low, stats.high)
                result = NativeHistoryPage(stream_id=stream_id, asin=context['asin'], pin=context['pin'], baseline=context['baseline'],
                    items=[point_response(point) for point in page.points],
                    extrema=SnapshotExtrema(lowest=money(Price(stats.lowest, 'INR', False)) if stats.lowest is not None else None,
                        highest=money(Price(stats.highest, 'INR', False)) if stats.highest is not None else None,
                        price_count=stats.price_count, observation_count=stats.observation_count),
                    latest_point=projected.get(stats.high), last_successful_point=projected.get(stats.successful),
                    last_successful_price_point=projected.get(stats.successful_price), snapshot_sequence=snapshot['sequence'],
                    snapshot_expires_at=datetime.fromtimestamp(snapshot['expires'], UTC), next_cursor=next_cursor, previous_cursor=previous_cursor)
            return bounded_response(result)
        except (ValueError, ValidationError, SQLAlchemyError, DatabaseOperationError):
            raise AuthFailure(503, 'Private history is temporarily unavailable.') from None

    def decision_page(self, token, subscription_id, stream_id, *, limit=100, cursor=None):
        try:
            with self._owned(token, subscription_id) as (session, subscription, product):
                context = self._context(session, subscription, product, stream_id)
                _, scope = self._stream(session, product, stream_id, PrivateNativeOrigin.NATIVE_HTTPS)
                snapshot, binding = self._snapshot(session, token, subscription, scope, 'decisions', limit, cursor)
                decision = TrackingAlertDecision
                matched = select(decision).where(
                        decision.triggering_observation_id == StockCheckAttempt.id,
                        decision.source_subscription_id == subscription.id, decision.stream_id == stream_id,
                        _visible('stocktracker.tracking_alert_decisions').bindparams(
                            visibility=snapshot['visibility'])).correlate(StockCheckAttempt).limit(1).lateral()
                selected = aliased(decision, matched)
                # Only the unique identity is inside the limited lookup. Other
                # filters must not invite recipient-wide scans per observation.
                # Apply them before BOTH the page and opposite-probe limits.
                query = self._query(subscription, stream_id, snapshot['visibility']).join(matched, true()).where(
                    StockCheckAttempt.stream_sequence <= snapshot['sequence'],
                    selected.recipient_id == subscription.user_id, selected.subscription_id == subscription.id,
                    selected.origin == 'NATIVE_HTTPS', selected.delivery_allowed.is_(False)).with_only_columns(selected)
                newer = snapshot['direction'] == 'newer'
                sequence = StockCheckAttempt.stream_sequence
                bound = (sequence > snapshot['anchor'] if newer else
                    sequence < snapshot['anchor'] if snapshot['anchor'] else True)
                # Order by the indexed observation column. Its composite FK proves
                # equality with triggering_sequence without sorting all decisions.
                order = sequence.asc() if newer else sequence.desc()
                candidates = list(session.scalars(query.where(bound).order_by(order).limit(limit+1)))
                rows = candidates[:limit]
                rows.sort(key=lambda row: row.triggering_sequence)
                older = newer_page = False
                if rows:
                    opposite_bound = sequence < rows[0].triggering_sequence if newer else sequence > rows[-1].triggering_sequence
                    opposite = session.scalar(query.with_only_columns(sequence).where(opposite_bound).limit(1)) is not None
                    older, newer_page = (opposite, len(candidates) > limit) if newer else (len(candidates) > limit, opposite)
                next_cursor, previous_cursor = self._cursors(token, binding, snapshot,
                    [row.triggering_sequence for row in rows],
                    0 if older else rows[0].triggering_sequence if rows else 0,
                    MAX_SEQUENCE if newer_page else rows[-1].triggering_sequence if rows else 0)
                result = NativeDecisionPage(**context, items=[NativeDecision(id=row.id, kind=row.kind,
                    triggering_sequence=row.triggering_sequence, previous_sequence=row.previous_sequence,
                    target_price=money(Price(row.target_price_inr, 'INR', False)) if row.target_price_inr is not None else None,
                    created_at=row.created_at) for row in rows], snapshot_sequence=snapshot['sequence'],
                    snapshot_expires_at=datetime.fromtimestamp(snapshot['expires'], UTC), next_cursor=next_cursor, previous_cursor=previous_cursor)
            return bounded_response(result)
        except (ValueError, ValidationError, SQLAlchemyError, DatabaseOperationError):
            raise AuthFailure(503, 'Private decisions are temporarily unavailable.') from None
