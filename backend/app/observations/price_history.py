"""Pure saved-price projection; no fetching, alerts or claims of live provenance."""
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Iterable
from uuid import UUID

from ..products.normalization import normalize_amazon_in_product
from ..providers import Availability, ComparisonContext, OfferContext, Price, ProductIdentity
from .tracking import MAX_SEQUENCE, _context, _offer_key, decode_scope, encode_scope, restore_observation


class EvidenceOrigin(StrEnum):
    OFFLINE_FIXTURE = 'OFFLINE_FIXTURE'
    UNVERIFIED = 'UNVERIFIED'


class PrivateNativeOrigin(StrEnum):
    """Not accepted by existing preview schemas or request origin parameters."""
    NATIVE_HTTPS = 'NATIVE_HTTPS'


class GapReason(StrEnum):
    UNKNOWN = 'UNKNOWN'
    MISSING_PRICE = 'MISSING_PRICE'
    INVALID_EVIDENCE = 'INVALID_EVIDENCE'


class PriceHistoryDataError(ValueError):
    """Inconsistent stored scope/order; never include source data in the message."""


@dataclass(frozen=True)
class HistoryScope:
    stream_id: UUID
    identity: ProductIdentity
    context: OfferContext
    provider_id: str
    baseline_version: str
    origin: EvidenceOrigin

    @property
    def live_verified(self) -> bool:
        # simulated=False is a domain flag, not evidence of a genuine API fetch.
        return False


@dataclass(frozen=True)
class PricePoint:
    observation_id: UUID
    sequence: int
    availability: Availability
    check_started_at: datetime
    check_completed_at: datetime
    observed_at: datetime | None
    price: Price | None
    gap_reason: GapReason | None


@dataclass(frozen=True)
class TrackedExtrema:
    lowest: Price | None
    highest: Price | None
    price_count: int
    observation_count: int


@dataclass(frozen=True)
class PriceHistory:
    scope: HistoryScope
    points: tuple[PricePoint, ...]
    extrema: TrackedExtrema
    next_sequence: int | None
    snapshot_sequence: int
    latest_point: PricePoint | None = None


def history_scope(product, stream, origin: EvidenceOrigin) -> HistoryScope:
    if not isinstance(origin, (EvidenceOrigin, PrivateNativeOrigin)):
        raise ValueError('Explicit saved-evidence origin required')
    try:
        current = _context(product)
        identity = ProductIdentity(stream.namespace, stream.external_id)
        context = OfferContext(seller_id=stream.offer_seller_id, condition=stream.offer_condition,
                               tracking=decode_scope(stream.tracking_context))
        # A PIN scope is validated here; each observation must supply its own evidence.
        ComparisonContext(stream.provider_id, context.tracking, None, stream.baseline_version)
        if (not isinstance(stream.id, UUID) or stream.product_id != product.id
                or stream.simulated is not False or stream.provider_id == 'mock-stock'
                or identity != ProductIdentity(product.namespace, product.external_id)
                or normalize_amazon_in_product(identity.product_id).identity != identity
                or stream.tracking_context != encode_scope(current.tracking)
                or stream.offer_key != _offer_key(context)):
            raise ValueError()
        return HistoryScope(stream.id, identity, context, stream.provider_id, stream.baseline_version, origin)
    except (ValueError, TypeError, AttributeError):
        raise PriceHistoryDataError('Stored price-history scope is inconsistent') from None


def validate_bounds(limit: int, after_sequence: int, through_sequence: int) -> None:
    if (type(limit) is not int or not 1 <= limit <= 100
            or type(after_sequence) is not int or type(through_sequence) is not int
            or not 0 <= after_sequence <= through_sequence <= MAX_SEQUENCE):
        raise ValueError('Invalid price-history bounds')


def matches_origin(row, job_kind, origin: EvidenceOrigin) -> bool:
    if origin == PrivateNativeOrigin.NATIVE_HTTPS:
        return row.real_job_id is not None and job_kind == 'NATIVE_HTTPS'
    if origin == EvidenceOrigin.UNVERIFIED:
        return row.real_job_id is None and job_kind is None
    return row.real_job_id is not None and job_kind == 'OFFLINE_EXECUTION'


def project_history(scope: HistoryScope, product, stream, rows: Iterable, *,
                    through_sequence: int, after_sequence: int = 0, limit: int = 50) -> PriceHistory:
    """Bounded output, full-snapshot extrema, linear scan with constant page memory.

    Attempt sequence is canonical chronology. Receipt times are retained verbatim,
    including overlapping attempts; gaps and repeated prices are never collapsed.
    Invalid individual evidence becomes a gap; broken scope/order fails closed.
    """
    validate_bounds(limit, after_sequence, through_sequence)
    if scope != history_scope(product, stream, scope.origin):
        raise PriceHistoryDataError('Stored price-history scope is inconsistent')
    points, lowest, highest = [], None, None
    count = price_count = previous_sequence = 0
    previous_started = previous_completed = None
    more = False
    latest = None
    for row, job_kind in rows:
        if type(row.stream_sequence) is not int or not 1 <= row.stream_sequence <= MAX_SEQUENCE:
            raise PriceHistoryDataError('Stored price-history order is inconsistent')
        if row.stream_sequence > through_sequence:
            continue
        if not matches_origin(row, job_kind, scope.origin):
            continue
        if (not isinstance(row.id, UUID) or type(row.stream_sequence) is not int
                or not previous_sequence < row.stream_sequence <= MAX_SEQUENCE):
            raise PriceHistoryDataError('Stored price-history order is inconsistent')
        try:
            started, completed = row.check_started_at, row.check_completed_at
            if (started.tzinfo is None or completed.tzinfo is None or completed < started
                    or (previous_started is not None and started < previous_started)
                    or (previous_completed is not None and completed < previous_completed)):
                raise ValueError()
        except (ValueError, TypeError, AttributeError):
            raise PriceHistoryDataError('Stored price-history chronology is inconsistent') from None
        previous_sequence, previous_started, previous_completed = row.stream_sequence, started, completed
        try:
            if (row.price_amount is None) != (row.price_currency is None):
                raise ValueError()
            result = restore_observation(row, stream, product)
            if result.observed_at is not None and not started <= result.observed_at <= completed:
                raise ValueError()
            price = result.price
            gap = (GapReason.UNKNOWN if result.availability == Availability.UNKNOWN else
                   GapReason.MISSING_PRICE if price is None else None)
            point = PricePoint(row.id, row.stream_sequence, result.availability, started, completed,
                               result.observed_at, price, gap)
        except (ValueError, TypeError, AttributeError):
            point = PricePoint(row.id, row.stream_sequence, Availability.UNKNOWN, started, completed,
                               None, None, GapReason.INVALID_EVIDENCE)
        count += 1
        latest = point
        if point.price is not None:
            price_count += 1
            if lowest is None or point.price.amount < lowest.amount:
                lowest = point.price
            if highest is None or point.price.amount > highest.amount:
                highest = point.price
        if row.stream_sequence > after_sequence:
            if len(points) < limit:
                points.append(point)
            else:
                more = True
    return PriceHistory(scope, tuple(points), TrackedExtrema(lowest, highest, price_count, count),
                        points[-1].sequence if more else None, through_sequence, latest)
