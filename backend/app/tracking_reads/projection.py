"""Validate domain evidence and emit bounded explicit preview contracts."""
from decimal import Decimal

from ..auth.service import AuthFailure
from ..observations.price_history import GapReason
from ..observations.tracking import _offer_key
from ..providers import Availability
from .schemas import ExtremaResponse, LatestResponse, Money, PointResponse, ScopeResponse, SummaryResponse


def bounded_response(value):
    if len(value.model_dump_json().encode('utf-8')) > 131072:
        raise AuthFailure(503, 'Tracking response exceeds its safe size limit.')
    return value


def money(value):
    return Money(amount=value.amount) if value is not None else None


def scope_response(scope):
    return ScopeResponse(stream_id=scope.stream_id, asin=scope.identity.product_id,
        provider_id=scope.provider_id, mode=scope.context.tracking.mode, pin=scope.context.tracking.pin,
        offer_key=_offer_key(scope.context), baseline_version=scope.baseline_version, origin=scope.origin)


def extrema_response(value):
    return ExtremaResponse(lowest=money(value.lowest), highest=money(value.highest),
        price_count=value.price_count, observation_count=value.observation_count)


def point_response(point):
    return PointResponse(observation_id=point.observation_id, sequence=point.sequence,
        availability=point.availability, check_started_at=point.check_started_at,
        check_completed_at=point.check_completed_at, observed_at=point.observed_at,
        price=money(point.price), gap_reason=point.gap_reason)


def summary_response(history, evidence):
    point = history.latest_point
    latest = None
    if point is not None:
        latest = LatestResponse(**point_response(point).model_dump(), current_price=money(point.price))
        if evidence is not None and point.gap_reason != GapReason.INVALID_EVIDENCE:
            if (evidence.identity != history.scope.identity or evidence.context != history.scope.context
                    or evidence.provider_id != history.scope.provider_id or evidence.comparison is None
                    or evidence.comparison.baseline_version != history.scope.baseline_version
                    or evidence.availability != point.availability or evidence.price != point.price
                    or evidence.observed_at != point.observed_at):
                raise AuthFailure(503, 'Tracking evidence is inconsistent.')
            latest.delivery_evidence_matches_pin = evidence.comparison.location_verified
            metadata = evidence.metadata
            if metadata is not None and point.availability != Availability.UNKNOWN:
                if metadata.image: latest.image_url = metadata.image.url
                if metadata.rating:
                    latest.rating = metadata.rating.value
                    latest.ratings_count = metadata.rating.ratings_count
                reference = metadata.reference_price
                if (reference is not None and point.price is not None
                        and reference.price.amount > 0 and reference.price.amount >= point.price.amount):
                    latest.reference_price, latest.reference_price_kind = money(reference.price), reference.kind
                    latest.discount_percentage = ((reference.price.amount - point.price.amount)
                        / reference.price.amount * 100).quantize(Decimal('0.01'))
        # Revalidate fields assigned after construction, including metadata bounds.
        latest = LatestResponse.model_validate(latest.model_dump())
    return bounded_response(SummaryResponse(scope=scope_response(history.scope), latest=latest,
        extrema=extrema_response(history.extrema), snapshot_sequence=history.snapshot_sequence))
