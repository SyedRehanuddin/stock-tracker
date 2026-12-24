"""Deterministic saved-evidence policy; never a provider or delivery request."""
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

import pytest

from backend.app.events.tracking_policy import AlertEvidence, DecisionKind, decide
from backend.app.observations.price_history import EvidenceOrigin, GapReason, history_scope, project_history
from backend.app.providers import Availability, Price
from backend.tests.test_price_history import NOW, row, stored


def pair(previous='120', current='90', *, previous_state=Availability.AVAILABLE,
         current_state=Availability.AVAILABLE, pin=None):
    product, stream = stored(pin)
    scope = history_scope(product, stream, EvidenceOrigin.OFFLINE_FIXTURE)
    values = [row(product, stream, 1, previous, previous_state, real_job_id=uuid4()),
              row(product, stream, 2, current, current_state, real_job_id=uuid4())]
    points = project_history(scope, product, stream, [(v, 'OFFLINE_EXECUTION') for v in values],
                             through_sequence=2).points
    return [AlertEvidence(scope, point) for point in points]


def target(amount='100'):
    return Price(Decimal(amount), 'INR', False)


@pytest.mark.parametrize('previous,current,expected', [
    ('120', '90', 'TARGET_PRICE'), ('120', '100', 'TARGET_PRICE'),
    ('100', '90', 'ALREADY_MET'), ('90', '90', 'ALREADY_MET'),
    ('120', '120', 'NO_ALERT'), ('90', '120', 'NO_ALERT'),
    ('100.001', '100', 'TARGET_PRICE'), ('1', '0', 'TARGET_PRICE'),
])
def test_target_crossing_is_strict_and_uses_exact_current_prices(previous, current, expected):
    before, after = pair(previous, current)
    threshold = target('0' if current == '0' else '100')
    assert decide(before, after, target=threshold, restock_enabled=False).value == expected


def test_initial_below_target_is_a_condition_not_a_price_drop():
    _, after = pair()
    assert decide(None, after, target=target(), restock_enabled=True) == DecisionKind.ALREADY_MET


@pytest.mark.parametrize('state', list(Availability))
def test_current_unknown_or_unavailable_never_generates_an_alert(state):
    before, after = pair(current=None, current_state=state)
    assert decide(before, after, target=target(), restock_enabled=True) == DecisionKind.NO_ALERT


@pytest.mark.parametrize('before_price,after_price', [(None, None), (None, '90'), ('120', None)])
def test_confirmed_restock_needs_stock_evidence_not_prices(before_price, after_price):
    before, after = pair(before_price, after_price, previous_state=Availability.UNAVAILABLE)
    assert decide(before, after, target=target(), restock_enabled=True) == DecisionKind.RESTOCK
    assert decide(before, after, target=None, restock_enabled=False) == DecisionKind.NO_ALERT


@pytest.mark.parametrize('previous', [Availability.UNKNOWN, Availability.AVAILABLE])
def test_unknown_gap_and_repeated_available_do_not_restock(previous):
    before, after = pair(previous=None, previous_state=previous)
    assert decide(before, after, target=None, restock_enabled=True) == DecisionKind.NO_ALERT


@pytest.mark.parametrize('side', ['previous', 'current'])
@pytest.mark.parametrize('gap', [GapReason.UNKNOWN, GapReason.INVALID_EVIDENCE])
def test_invalid_evidence_breaks_continuity(side, gap):
    before, after = pair()
    original = before if side == 'previous' else after
    bad = replace(original, point=replace(original.point, gap_reason=gap, price=None))
    result = decide(bad if side == 'previous' else before, bad if side == 'current' else after,
                    target=target(), restock_enabled=True)
    assert result == (DecisionKind.ALREADY_MET if side == 'previous' else DecisionKind.NO_ALERT)


@pytest.mark.parametrize('dimension', ['stream_id', 'provider_id', 'baseline_version', 'origin', 'context', 'identity'])
def test_comparison_context_changes_do_not_produce_a_crossing(dimension):
    from backend.app.providers import AmazonTrackingScope, OfferContext, ProductIdentity, TrackingMode
    before, after = pair()
    change = {'stream_id': uuid4(), 'provider_id': 'other-provider', 'baseline_version': '2',
        'origin': EvidenceOrigin.UNVERIFIED,
        'context': OfferContext(tracking=AmazonTrackingScope(TrackingMode.PIN_SPECIFIC, '700001')),
        'identity': ProductIdentity('amazon-in', 'B0OTHER001')}[dimension]
    before = replace(before, scope=replace(before.scope, **{dimension: change}))
    assert decide(before, after, target=target(), restock_enabled=True) == DecisionKind.ALREADY_MET


@pytest.mark.parametrize('dimension', ['seller_id', 'condition'])
def test_offer_changes_break_comparison(dimension):
    before, after = pair()
    context = replace(before.scope.context, **{dimension: 'synthetic-other'})
    before = replace(before, scope=replace(before.scope, context=context))
    assert decide(before, after, target=target(), restock_enabled=True) != DecisionKind.TARGET_PRICE


@pytest.mark.parametrize('price', [None, Price(Decimal('90'), 'USD', False)])
def test_missing_or_non_inr_previous_price_cannot_create_a_target_crossing(price):
    before, after = pair()
    before = replace(before, point=replace(before.point, price=price))
    assert decide(before, after, target=target(), restock_enabled=True) == DecisionKind.ALREADY_MET


@pytest.mark.parametrize('origin', list(EvidenceOrigin))
def test_only_explicit_offline_fixture_decisions_are_supported(origin):
    before, after = pair()
    before = replace(before, scope=replace(before.scope, origin=origin))
    after = replace(after, scope=replace(after.scope, origin=origin))
    expected = DecisionKind.TARGET_PRICE if origin == EvidenceOrigin.OFFLINE_FIXTURE else DecisionKind.NO_ALERT
    assert decide(before, after, target=target(), restock_enabled=True) == expected
    assert not after.scope.live_verified


@pytest.mark.parametrize('baseline', [1, 2])
def test_preference_change_starts_a_fresh_comparison_baseline(baseline):
    before, after = pair()
    expected = DecisionKind.ALREADY_MET if baseline == 1 else DecisionKind.NO_ALERT
    assert decide(before, after, target=target(), restock_enabled=True, baseline_sequence=baseline) == expected


def test_sequence_gap_and_backwards_receipt_are_not_comparable():
    before, after = pair()
    for bad in [replace(after.point, sequence=3),
                replace(after.point, observed_at=before.point.observed_at - timedelta(seconds=1))]:
        assert decide(before, replace(after, point=bad), target=target(), restock_enabled=True) != DecisionKind.TARGET_PRICE


@pytest.mark.parametrize('bad', [Price(Decimal('100'), 'USD', False), Price(Decimal('100'), 'INR', True), '100'])
def test_target_must_be_validated_real_inr_money(bad):
    before, after = pair()
    with pytest.raises(ValueError): decide(before, after, target=bad, restock_enabled=True)


def test_no_target_and_no_restock_preference_never_invents_an_alert():
    before, after = pair()
    assert decide(before, after, target=None, restock_enabled=False) == DecisionKind.NO_ALERT


def test_overlapping_attempts_are_not_a_trusted_price_crossing():
    before, after = pair()
    before = replace(before, point=replace(before.point,
        check_completed_at=after.point.check_started_at + timedelta(seconds=1)))
    assert decide(before, after, target=target(), restock_enabled=True) == DecisionKind.ALREADY_MET
