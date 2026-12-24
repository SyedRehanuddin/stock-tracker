"""Synthetic saved evidence only; no engine, provider or network execution."""
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest

from backend.app.observations.price_history import (
    EvidenceOrigin, GapReason, PriceHistoryDataError, history_scope, project_history,
)
from backend.app.observations.tracking import _offer_key
from backend.app.providers import AmazonTrackingScope, Availability, ErrorCode, OfferContext, TrackingMode

NOW = datetime(2026, 10, 21, tzinfo=UTC)


def stored(pin=None):
    context = OfferContext(tracking=AmazonTrackingScope(
        TrackingMode.GENERAL if pin is None else TrackingMode.PIN_SPECIFIC, pin))
    product = SimpleNamespace(id=uuid4(), namespace='amazon-in', external_id='B0R5TEST01',
        simulated=False, delivery_region='GENERAL' if pin is None else 'PIN:' + pin,
        seller_id=None, condition=None)
    stream = SimpleNamespace(id=uuid4(), product_id=product.id, namespace='amazon-in',
        external_id=product.external_id, simulated=False, provider_id='synthetic-r5',
        tracking_context=product.delivery_region, offer_key=_offer_key(context),
        offer_seller_id=None, offer_condition=None, baseline_version='1')
    return product, stream


def row(product, stream, sequence=1, amount='125.50', state=Availability.AVAILABLE, **changes):
    time = NOW + timedelta(minutes=sequence)
    values = dict(id=uuid4(), product_id=product.id, stream_id=stream.id,
        stream_sequence=sequence, provider_id=stream.provider_id, simulated=False,
        tracking_context=stream.tracking_context,
        verified_pin=stream.tracking_context[4:] if stream.tracking_context.startswith('PIN:') else None,
        source_product_name='Synthetic saved object', availability=state,
        check_started_at=time, check_completed_at=time + timedelta(seconds=10),
        observed_at=time + timedelta(seconds=5), real_job_id=None,
        price_amount=Decimal(amount) if amount is not None else None,
        price_currency='INR' if amount is not None else None,
        error_code=None, error_details=None, retryable=False, image_url=None,
        reference_price_amount=None, reference_price_currency=None, reference_price_kind=None,
        customer_rating=None, ratings_count=None)
    if state == Availability.UNKNOWN:
        values.update(price_amount=None, price_currency=None, observed_at=None,
                      source_product_name=None, error_code=ErrorCode.TIMEOUT, retryable=True)
    values.update(changes)
    return SimpleNamespace(**values)


def history(rows=(), *, product=None, stream=None, origin=EvidenceOrigin.UNVERIFIED, **kwargs):
    if product is None:
        product, stream = stored()
    return project_history(history_scope(product, stream, origin), product, stream,
                           rows, through_sequence=kwargs.pop('through_sequence', 100), **kwargs)


def test_empty_history_has_no_invented_prices_or_live_evidence():
    result = history()
    assert result.points == () and result.extrema.lowest is None and result.extrema.highest is None
    assert result.extrema.observation_count == result.extrema.price_count == 0
    assert not result.scope.live_verified and result.next_sequence is None


def test_exact_current_prices_repetitions_and_extrema_over_full_snapshot():
    p, s = stored()
    rows = [(row(p, s, i, amount), None) for i, amount in enumerate(
        ['125.123', '0', '125.123', '200.99'], 1)]
    rows[0][0].reference_price_amount = Decimal('99999')
    rows[0][0].reference_price_currency = 'INR'
    rows[0][0].reference_price_kind = 'MRP'
    result = history(rows, product=p, stream=s, limit=2)
    assert [v.price.amount for v in result.points] == [Decimal('125.123'), Decimal('0')]
    assert result.extrema.lowest.amount == 0 and result.extrema.highest.amount == Decimal('200.99')
    assert result.extrema.price_count == result.extrema.observation_count == 4
    assert result.next_sequence == 2
    second = history(rows, product=p, stream=s, after_sequence=2, limit=2)
    assert [v.sequence for v in second.points] == [3, 4] and second.next_sequence is None
    assert second.extrema == result.extrema


@pytest.mark.parametrize('state', list(Availability))
def test_null_prices_are_gaps_and_keep_actual_availability(state):
    p, s = stored(); value = row(p, s, amount=None, state=state)
    result = history([(value, None)], product=p, stream=s)
    point = result.points[0]
    assert point.availability == state and point.price is None
    assert point.gap_reason == (GapReason.UNKNOWN if state == Availability.UNKNOWN else GapReason.MISSING_PRICE)
    assert point.observed_at == value.observed_at and result.extrema.lowest is None


def test_unavailable_saved_current_price_is_historical_evidence_not_a_purchase_claim():
    p, s = stored(); value = row(p, s, state=Availability.UNAVAILABLE)
    result = history([(value, None)], product=p, stream=s)
    assert result.points[0].availability == Availability.UNAVAILABLE
    assert result.extrema.lowest.amount == Decimal('125.50')


@pytest.mark.parametrize('changes', [
    {'provider_id': 'other'}, {'product_id': uuid4()}, {'stream_id': uuid4()},
    {'tracking_context': 'PIN:700001'}, {'simulated': True}, {'verified_pin': '700001'},
    {'price_currency': 'USD'}, {'price_amount': Decimal('-1')},
    {'price_amount': None}, {'price_amount': Decimal('NaN')},
    {'source_product_name': None}, {'observed_at': NOW},
    {'observed_at': NOW + timedelta(days=1)}, {'image_url': 'http://unsafe.invalid/x'},
])
def test_invalid_saved_evidence_is_an_explicit_gap_never_an_extremum(changes):
    p, s = stored(); value = row(p, s, **changes)
    result = history([(value, None)], product=p, stream=s)
    assert result.points[0].gap_reason == GapReason.INVALID_EVIDENCE
    assert result.points[0].availability == Availability.UNKNOWN
    assert result.points[0].observed_at is None and result.extrema.price_count == 0


@pytest.mark.parametrize('pin', ['700001', '110001'])
def test_pin_evidence_is_required_and_scoped(pin):
    p, s = stored(pin); value = row(p, s)
    assert history([(value, None)], product=p, stream=s).extrema.price_count == 1
    value.verified_pin = '400001'
    assert history([(value, None)], product=p, stream=s).points[0].gap_reason == GapReason.INVALID_EVIDENCE


def test_explicit_origin_cohorts_never_mix_or_claim_genuine_live_data():
    p, s = stored(); first = row(p, s, 1, '1'); second = row(p, s, 2, '4000', real_job_id=uuid4())
    values = [(first, None), (second, 'OFFLINE_EXECUTION')]
    for origin, amount in [(EvidenceOrigin.UNVERIFIED, 1), (EvidenceOrigin.OFFLINE_FIXTURE, 4000)]:
        result = history(values, product=p, stream=s, origin=origin)
        assert result.extrema.lowest.amount == amount and result.extrema.observation_count == 1
        assert result.scope.origin == origin and not result.scope.live_verified
    second.real_job_id = uuid4()
    assert history([(second, 'LIFECYCLE')], product=p, stream=s,
                   origin=EvidenceOrigin.OFFLINE_FIXTURE).points == ()


@pytest.mark.parametrize('field,value', [
    ('product_id', uuid4()), ('external_id', 'B0WRONG001'), ('simulated', True),
    ('offer_key', '0' * 64), ('tracking_context', 'PIN:700001'), ('provider_id', 'mock-stock'),
])
def test_corrupt_scope_fails_closed(field, value):
    p, s = stored(); setattr(s, field, value)
    with pytest.raises(PriceHistoryDataError): history_scope(p, s, EvidenceOrigin.UNVERIFIED)


def test_historical_offer_semantics_survive_current_product_selector_change():
    p, s = stored(); p.condition = 'USED'
    result = history([(row(p, s), None)], product=p, stream=s)
    assert result.scope.context.condition is None and result.extrema.price_count == 1


@pytest.mark.parametrize('options', [
    {'limit': 0}, {'limit': 101}, {'limit': True}, {'after_sequence': -1},
    {'after_sequence': True}, {'after_sequence': 101}, {'through_sequence': -1},
    {'through_sequence': 2**63}, {'through_sequence': True},
])
def test_bounds_are_strict(options):
    with pytest.raises(ValueError): history(**options)


@pytest.mark.parametrize('sequences', [[1, 1], [2, 1]])
def test_duplicate_or_out_of_order_sequences_fail_closed(sequences):
    p, s = stored()
    with pytest.raises(PriceHistoryDataError):
        history([(row(p, s, i), None) for i in sequences], product=p, stream=s)


def test_snapshot_boundary_excludes_newer_prices_and_preserves_receipts():
    p, s = stored(); first = row(p, s, 1, '100'); second = row(p, s, 2, '1')
    result = history([(first, None), (second, None)], product=p, stream=s, through_sequence=1)
    assert result.extrema.lowest.amount == 100 and result.points[0].observed_at == first.observed_at


def test_origin_must_be_explicit_enum_not_arbitrary_live_label():
    p, s = stored()
    with pytest.raises(ValueError): history_scope(p, s, 'live')


@pytest.mark.parametrize('sequence', [None, True, 0, -1, '1'])
def test_invalid_sequence_is_a_sanitized_integrity_failure(sequence):
    p, s = stored(); value = row(p, s); value.stream_sequence = sequence
    with pytest.raises(PriceHistoryDataError): history([(value, None)], product=p, stream=s)


@pytest.mark.parametrize('field', ['check_started_at', 'check_completed_at'])
def test_regressed_attempt_chronology_fails_closed(field):
    p, s = stored(); first, second = row(p, s, 1), row(p, s, 2)
    setattr(second, field, NOW)
    with pytest.raises(PriceHistoryDataError):
        history([(first, None), (second, None)], product=p, stream=s)


def test_overlapping_attempt_receipts_are_preserved_without_timestamp_fabrication():
    p, s = stored(); first, second = row(p, s, 1), row(p, s, 2)
    first.check_completed_at = NOW + timedelta(minutes=4)
    first.observed_at = NOW + timedelta(minutes=3)
    second.check_completed_at = NOW + timedelta(minutes=5)
    second.observed_at = NOW + timedelta(minutes=2, seconds=5)
    result = history([(first, None), (second, None)], product=p, stream=s)
    assert [v.sequence for v in result.points] == [1, 2]
    assert [v.observed_at for v in result.points] == [first.observed_at, second.observed_at]


@pytest.mark.parametrize('receipt', [None, datetime(2026, 10, 21)])
def test_known_stock_with_missing_or_naive_receipt_is_invalid_evidence(receipt):
    p, s = stored()
    result = history([(row(p, s, observed_at=receipt), None)], product=p, stream=s)
    assert result.points[0].gap_reason == GapReason.INVALID_EVIDENCE
    assert result.extrema.price_count == 0


def test_interleaved_provenance_paging_preserves_sequence_and_snapshot_boundaries():
    p, s = stored()
    rows = [(row(p, s, i, str(i), real_job_id=uuid4() if i % 2 == 0 else None),
             'OFFLINE_EXECUTION' if i % 2 == 0 else None) for i in range(1, 7)]
    first = history(rows, product=p, stream=s, origin=EvidenceOrigin.OFFLINE_FIXTURE,
                    through_sequence=4, limit=1)
    second = history(rows, product=p, stream=s, origin=EvidenceOrigin.OFFLINE_FIXTURE,
                     through_sequence=first.snapshot_sequence, after_sequence=first.next_sequence, limit=1)
    assert [v.sequence for v in first.points + second.points] == [2, 4]
    assert first.extrema == second.extrema and second.extrema.highest.amount == 4
    assert first.extrema.observation_count == 2 and second.next_sequence is None
