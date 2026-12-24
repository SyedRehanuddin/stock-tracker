"""Synthetic offline Amazon domain evidence; no adapter, storage or alert execution."""
from dataclasses import FrozenInstanceError, replace
from datetime import UTC, datetime
from decimal import Decimal
import socket

import pytest

from backend.app import providers as domain


NOW = datetime(2026, 10, 20, tzinfo=UTC)
IDENTITY = domain.ProductIdentity('amazon-in', 'B0R1TEST01')


@pytest.fixture(autouse=True)
def prohibit_network(monkeypatch):
    def blocked(*args, **kwargs):
        raise AssertionError('Offline domain attempted network access')
    for name in ('create_connection', 'getaddrinfo'):
        monkeypatch.setattr(socket, name, blocked)
    for name in ('connect', 'connect_ex'):
        monkeypatch.setattr(socket.socket, name, blocked)


def scope(pin=None):
    mode = domain.TrackingMode.GENERAL if pin is None else domain.TrackingMode.PIN_SPECIFIC
    return domain.AmazonTrackingScope(mode, pin)


def comparison(pin=None, verified=False, **changes):
    values = dict(provider_id='synthetic-provider', scope=scope(pin),
                  verified_pin=pin if verified else None)
    values.update(changes)
    return domain.ComparisonContext(**values)


def result(pin=None, verified=False, **changes):
    values = dict(identity=IDENTITY, context=domain.OfferContext(tracking=scope(pin)),
                  provider_id='synthetic-provider', simulated=False,
                  product_name='Synthetic Amazon domain object',
                  availability=domain.Availability.AVAILABLE,
                  check_started_at=NOW, check_completed_at=NOW, observed_at=NOW,
                  comparison=comparison(pin, verified))
    values.update(changes)
    return domain.StockResult(**values)


def inr(amount='100.00', simulated=False):
    return domain.Price(Decimal(amount), 'INR', simulated)


def test_general_scope_explicitly_has_no_verified_delivery_location():
    value = scope()
    assert value.mode == domain.TrackingMode.GENERAL
    assert value.pin is None
    assert not comparison().location_verified


def test_pin_syntax_does_not_claim_assignment_or_provider_verification():
    value = scope('560001')
    assert value.pin == '560001'
    assert not comparison('560001').location_verified
    assert comparison('560001', verified=True).location_verified
    with pytest.raises(FrozenInstanceError):
        value.pin = '110001'


@pytest.mark.parametrize('pin', ['', '000001', '012345', '12345', '1234567',
                                    ' 560001', '560001 ', '５６０００１', '56A001',
                                    560001, True])
def test_pin_specific_scope_rejects_invalid_pin_syntax(pin):
    with pytest.raises(ValueError):
        domain.AmazonTrackingScope(domain.TrackingMode.PIN_SPECIFIC, pin)


def test_scope_rejects_implicit_modes_and_pin_in_general_mode():
    with pytest.raises(ValueError):
        domain.AmazonTrackingScope('GENERAL')
    with pytest.raises(ValueError):
        domain.AmazonTrackingScope(domain.TrackingMode.GENERAL, '560001')
    with pytest.raises(ValueError):
        domain.AmazonTrackingScope(domain.TrackingMode.PIN_SPECIFIC)


def test_typed_scope_cannot_conflict_with_legacy_delivery_region():
    with pytest.raises(ValueError):
        domain.OfferContext(tracking=scope('560001'), delivery_region='other')
    with pytest.raises(ValueError):
        domain.OfferContext(tracking='general')
    assert domain.OfferContext(delivery_region='SIM-NORTH').tracking is None


@pytest.mark.parametrize('state', [domain.Availability.AVAILABLE, domain.Availability.UNAVAILABLE])
def test_general_known_results_allow_missing_price_without_inventing_stock(state):
    value = result(availability=state)
    assert value.price is None
    assert value.successful
    assert not value.comparison.location_verified


@pytest.mark.parametrize('state', [domain.Availability.AVAILABLE, domain.Availability.UNAVAILABLE])
def test_known_pin_results_require_matching_verified_delivery_evidence(state):
    with pytest.raises(ValueError):
        result('560001', availability=state)
    assert result('560001', verified=True, availability=state).successful


def test_unknown_pin_can_record_unverified_context_without_claiming_stock_or_price():
    value = result('560001', availability=domain.Availability.UNKNOWN, observed_at=None,
                   product_name=None,
                   error=domain.ProviderError(domain.ErrorCode.UNKNOWN_AVAILABILITY,
                                              'No verified delivery evidence'))
    assert not value.successful
    assert not value.comparison.location_verified
    with pytest.raises(ValueError):
        replace(value, price=inr())


@pytest.mark.parametrize('changes', [dict(verified_pin='110001'), dict(verified_pin=560001),
                                    dict(scope='general'), dict(provider_id=''),
                                    dict(baseline_version=''), dict(baseline_version=True)])
def test_comparison_context_rejects_invalid_or_mismatched_evidence(changes):
    with pytest.raises(ValueError):
        comparison('560001', **changes)


def test_general_context_cannot_be_promoted_to_pin_specific():
    with pytest.raises(ValueError):
        comparison(verified_pin='560001')


@pytest.mark.parametrize('changes', [dict(comparison=None), dict(context=domain.OfferContext()),
                                    dict(comparison='invalid'),
                                    dict(provider_id='different-provider'),
                                    dict(identity=domain.ProductIdentity('amazon-in', 'bad-asin'))])
def test_real_amazon_result_requires_canonical_identity_and_consistent_context(changes):
    with pytest.raises(ValueError):
        result(**changes)


def test_result_rejects_comparison_scope_or_simulation_mismatch():
    with pytest.raises(ValueError):
        result(comparison=comparison('560001', verified=True))
    with pytest.raises(ValueError):
        result(simulated=True)


def test_comparison_key_isolates_product_provider_pin_offer_and_baseline():
    base = result()
    variants = [
        result(identity=domain.ProductIdentity('amazon-in', 'B0R1TEST02')),
        result(provider_id='second-provider', comparison=comparison(provider_id='second-provider')),
        result('560001', verified=True), result('110001', verified=True),
        result(context=domain.OfferContext(seller_id='synthetic-seller', tracking=scope())),
        result(context=domain.OfferContext(condition='new', tracking=scope())),
        result(comparison=comparison(baseline_version='2')),
    ]
    assert len({base.comparison_key, *(value.comparison_key for value in variants)}) == 8
    assert result().comparison_key == base.comparison_key


def test_unverified_unknown_remains_in_requested_pin_stream_to_break_future_comparisons():
    verified = result('560001', verified=True)
    unknown = result('560001', availability=domain.Availability.UNKNOWN, observed_at=None,
                     error=domain.ProviderError(domain.ErrorCode.UNKNOWN_AVAILABILITY,
                                                'Delivery context was not verified'))
    assert unknown.comparison != verified.comparison  # Evidence differs, stream does not.
    assert unknown.comparison_key == verified.comparison_key


def test_request_validation_rejects_other_product_or_offer_context():
    value = result()
    value.validate_request(IDENTITY, value.context)
    with pytest.raises(ValueError):
        value.validate_request(domain.ProductIdentity('amazon-in', 'B0R1TEST02'), value.context)
    with pytest.raises(ValueError):
        value.validate_request(IDENTITY, domain.OfferContext(tracking=scope('560001')))


def test_current_inr_price_and_explicit_reference_are_optional_independent_evidence():
    reference = domain.ReferencePrice(inr('125.00'), domain.ReferencePriceKind.MRP)
    metadata = domain.ProductMetadata(reference_price=reference)
    value = result(price=inr(), metadata=metadata)
    assert value.price.amount == Decimal('100.00')
    assert value.metadata.reference_price.kind == domain.ReferencePriceKind.MRP
    assert result(metadata=metadata).price is None  # Never infer current price from MRP.
    assert result(availability=domain.Availability.UNAVAILABLE, price=inr()).successful
    assert result(price=inr('0')).price.amount == 0


@pytest.mark.parametrize('amount', [Decimal('-1'), Decimal('NaN'), Decimal('Infinity'), 1.5, True])
def test_current_and_reference_prices_reuse_existing_decimal_validation(amount):
    with pytest.raises(ValueError):
        domain.Price(amount, 'INR', False)


def test_amazon_currency_reference_kind_and_simulation_are_validated():
    usd = domain.Price(Decimal('1'), 'USD', False)
    with pytest.raises(ValueError):
        result(price=usd)
    with pytest.raises(ValueError):
        domain.ReferencePrice(usd, domain.ReferencePriceKind.LIST_PRICE)
    with pytest.raises(ValueError):
        domain.ReferencePrice(inr(), 'MRP')
    with pytest.raises(ValueError):
        domain.ReferencePrice('100', domain.ReferencePriceKind.MRP)
    with pytest.raises(ValueError):
        result(metadata=domain.ProductMetadata(reference_price=domain.ReferencePrice(
            inr(simulated=True), domain.ReferencePriceKind.MRP)))


def test_unknown_cannot_carry_reference_price_or_mismatched_product_metadata():
    metadata = domain.ProductMetadata(reference_price=domain.ReferencePrice(
        inr(), domain.ReferencePriceKind.LIST_PRICE))
    with pytest.raises(ValueError):
        result(availability=domain.Availability.UNKNOWN, observed_at=None, metadata=metadata,
               error=domain.ProviderError(domain.ErrorCode.TIMEOUT, 'Synthetic timeout'))
    with pytest.raises(ValueError):
        result(availability=domain.Availability.UNKNOWN, observed_at=None,
               metadata=domain.ProductMetadata(rating=domain.CustomerRating(Decimal('4'), 10)),
               error=domain.ProviderError(domain.ErrorCode.IDENTITY_MISMATCH, 'Wrong source identity'))


@pytest.mark.parametrize('url', [
    'http://m.media-amazon.com/images/I/test.jpg',
    'https://m.media-amazon.com.attacker.invalid/images/I/test.jpg',
    'https://user:secret@m.media-amazon.com/images/I/test.jpg',
    'https://m.media-amazon.com:443/images/I/test.jpg',
    'https://127.0.0.1/images/I/test.jpg', 'data:image/png;base64,AAAA',
    'https://m.media-amazon.com/images/I/test.svg',
    'https://m.media-amazon.com/images/../test.jpg',
    'https://m.media-amazon.com/images/%2e%2e/test.jpg',
    'https://m.media-amazon.com/images/I/test.jpg?token=private',
    'https://m.media-amazon.com/images/I/test.jpg#fragment',
    'https://m.media-amazon.com/images/I/test.jpg\n',
    'https://m.media-amazon.com/images/I/' + 'a' * 2048 + '.jpg', None,
])
def test_image_metadata_rejects_unsafe_or_unapproved_urls_without_resolving_them(url):
    with pytest.raises(ValueError):
        domain.ProductImage(url)


def test_optional_photo_and_rating_are_immutable_synthetic_metadata_only():
    image = domain.ProductImage('https://m.media-amazon.com/images/I/synthetic._AC_SL100_.jpg')
    rating = domain.CustomerRating(Decimal('4.5'), 123)
    metadata = domain.ProductMetadata(image=image, rating=rating)
    assert result(metadata=metadata).metadata == metadata
    assert rating.ratings_count == 123
    with pytest.raises(FrozenInstanceError):
        metadata.rating = None
    assert domain.CustomerRating(ratings_count=0).value is None
    assert domain.CustomerRating(Decimal('4')).ratings_count is None


@pytest.mark.parametrize('value,count', [(Decimal('-0.1'), 1), (Decimal('5.1'), 1),
    (Decimal('NaN'), 1), (Decimal('Infinity'), 1), (4.5, 1), (True, 1),
    (Decimal('4'), -1), (Decimal('4'), True), (Decimal('4'), 1.5),
    (Decimal('4'), 0), (None, None)])
def test_rating_and_ratings_count_do_not_accept_invalid_or_invented_values(value, count):
    with pytest.raises(ValueError):
        domain.CustomerRating(value, count)


@pytest.mark.parametrize('field', ['image', 'reference_price', 'rating'])
def test_metadata_fields_require_their_validated_models(field):
    with pytest.raises(ValueError):
        domain.ProductMetadata(**{field: 'unvalidated'})


def test_existing_mock_contract_and_unsupported_amazon_behavior_are_preserved():
    provider = domain.MockStockProvider(clock=lambda: NOW)
    assert isinstance(provider, domain.StockProvider)
    value = provider.check(domain.ORBIT_MOUSE)
    assert value.availability == domain.Availability.UNAVAILABLE
    assert value.context == domain.OfferContext()
    assert value.metadata is None and value.comparison is None and value.comparison_key is None
    value.validate_request(domain.ORBIT_MOUSE, domain.OfferContext())
    unsupported = provider.check(IDENTITY)
    assert unsupported.availability == domain.Availability.UNKNOWN
    assert unsupported.error.code == domain.ErrorCode.UNSUPPORTED_IDENTIFIER
    assert unsupported.simulated
