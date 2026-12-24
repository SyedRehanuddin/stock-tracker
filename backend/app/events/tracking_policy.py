"""Offline eligibility only; never an event fan-out or notification permission."""
from dataclasses import dataclass
from enum import StrEnum

from ..observations.price_history import EvidenceOrigin, PrivateNativeOrigin, GapReason, HistoryScope, PricePoint
from ..observations.tracking import MAX_SEQUENCE
from ..providers import Availability, Price


class DecisionKind(StrEnum):
    NO_ALERT = 'NO_ALERT'
    ALREADY_MET = 'ALREADY_MET'
    TARGET_PRICE = 'TARGET_PRICE'
    RESTOCK = 'RESTOCK'


@dataclass(frozen=True)
class AlertEvidence:
    scope: HistoryScope
    point: PricePoint


def validate_target(value: Price | None) -> None:
    if value is not None and (not isinstance(value, Price) or value.currency != 'INR' or value.simulated is not False):
        raise ValueError('Target must be validated non-simulated INR money')


def _known(value, origin=EvidenceOrigin.OFFLINE_FIXTURE) -> bool:
    if not isinstance(value, AlertEvidence) or value.scope.origin != origin:
        return False
    point = value.point
    try:
        return (point.availability in {Availability.AVAILABLE, Availability.UNAVAILABLE}
            and point.gap_reason in {None, GapReason.MISSING_PRICE}
            and type(point.sequence) is int and 1 <= point.sequence <= MAX_SEQUENCE
            and point.observed_at is not None and point.observed_at.utcoffset() is not None
            and point.check_started_at <= point.observed_at <= point.check_completed_at
            and (point.price is None or (isinstance(point.price, Price)
                 and point.price.currency == 'INR' and point.price.simulated is False)))
    except (AttributeError, TypeError, ValueError):
        return False


def _decide(previous: AlertEvidence | None, current: AlertEvidence, *, target: Price | None,
           restock_enabled: bool, baseline_sequence: int = 0, origin=EvidenceOrigin.OFFLINE_FIXTURE) -> DecisionKind:
    validate_target(target)
    if (type(restock_enabled) is not bool or type(baseline_sequence) is not int
            or not 0 <= baseline_sequence <= MAX_SEQUENCE):
        raise ValueError('Explicit bounded alert preferences required')
    if not _known(current, origin) or current.point.sequence <= baseline_sequence:
        return DecisionKind.NO_ALERT
    after = current.point
    comparable = (_known(previous, origin) and previous.scope == current.scope
        and previous.point.sequence > baseline_sequence
        and after.sequence == previous.point.sequence + 1
        and after.check_started_at >= previous.point.check_started_at
        and after.check_started_at >= previous.point.check_completed_at
        and after.check_completed_at >= previous.point.check_completed_at
        and after.observed_at >= previous.point.observed_at)
    if after.availability != Availability.AVAILABLE:
        return DecisionKind.NO_ALERT
    if comparable:
        before = previous.point
        if restock_enabled and before.availability == Availability.UNAVAILABLE:
            return DecisionKind.RESTOCK
        if (target is not None and before.availability == Availability.AVAILABLE
                and before.price is not None and after.price is not None
                and before.price.amount > target.amount >= after.price.amount):
            return DecisionKind.TARGET_PRICE
    if target is not None and after.price is not None and after.price.amount <= target.amount:
        return DecisionKind.ALREADY_MET
    return DecisionKind.NO_ALERT


def decide(previous, current, *, target, restock_enabled, baseline_sequence=0):
    return _decide(previous, current, target=target, restock_enabled=restock_enabled,
                   baseline_sequence=baseline_sequence)


def decide_native(previous, current, *, target, restock_enabled, baseline_sequence=0):
    """Private receipt eligibility only, never permission to deliver."""
    return _decide(previous, current, target=target, restock_enabled=restock_enabled,
                   baseline_sequence=baseline_sequence, origin=PrivateNativeOrigin.NATIVE_HTTPS)
