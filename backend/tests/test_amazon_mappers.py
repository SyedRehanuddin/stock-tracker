"""Synthetic partial schemas supplied by the user; no live product evidence."""
from datetime import UTC, datetime, timedelta
from decimal import Decimal
import json
from pathlib import Path
import socket

import pytest

from backend.app.providers import (
    AmazonTrackingScope, Availability, OfferContext, ProductIdentity, TrackingMode,
)

NOW = datetime(2026, 10, 21, 12, tzinfo=UTC)
FIXTURES = Path(__file__).parent / 'fixtures' / 'amazon'


@pytest.fixture(autouse=True)
def offline_only(monkeypatch):
    def denied(*args, **kwargs):
        pytest.fail('Mapper attempted network or DNS access')
    monkeypatch.setattr(socket, 'getaddrinfo', denied)
    monkeypatch.setattr(socket.socket, 'connect', denied)


def fixture(provider, state='available'):
    prefix = 'asa' if provider == 'amazon-scraper-api' else 'clair'
    return json.loads((FIXTURES / f'{prefix}_{state}.json').read_text(encoding='utf-8'),
                      parse_float=Decimal)


def offer(provider):
    scope = (AmazonTrackingScope(TrackingMode.GENERAL) if provider == 'amazon-scraper-api'
             else AmazonTrackingScope(TrackingMode.PIN_SPECIFIC, '700001'))
    return OfferContext(tracking=scope)


def mapped(provider, payload=None, *, identity=None, context=None, **times):
    from backend.app.providers.amazon.mapping import amazon_scraper_result, clair_result
    value = fixture(provider) if payload is None else payload
    mapper = amazon_scraper_result if provider == 'amazon-scraper-api' else clair_result
    return mapper(value, identity or ProductIdentity('amazon-in', 'B0GQTSHLLR'),
                  context or offer(provider), started_at=times.get('started_at', NOW),
                  completed_at=times.get('completed_at', NOW + timedelta(seconds=1)))


def product(provider, payload):
    return payload if provider == 'amazon-scraper-api' else payload['product']


def unknown(result, code=None):
    assert result.availability == Availability.UNKNOWN and result.error is not None
    assert result.price is None and result.metadata is None and result.observed_at is None
    assert result.identity == ProductIdentity('amazon-in', 'B0GQTSHLLR')
    if code is not None:
        assert result.error.code == code


@pytest.mark.parametrize('provider,amount,pin,count', [
    ('amazon-scraper-api', '4013', None, None), ('clair', '4014', '700001', 2313),
])
def test_available_partial_response_maps_exact_identity_scope_and_optional_metadata(provider, amount, pin, count):
    result = mapped(provider)
    result.validate_request(ProductIdentity('amazon-in', 'B0GQTSHLLR'), offer(provider))
    assert result.successful and result.availability == Availability.AVAILABLE
    assert result.price.amount == Decimal(amount) and result.price.currency == 'INR'
    assert result.price.simulated is False and result.simulated is False
    assert result.provider_id == provider and result.comparison.verified_pin == pin
    assert result.comparison.baseline_version.endswith('receipt-v1')
    assert result.observed_at == NOW + timedelta(seconds=1)  # Receipt, not claimed scrape time.
    assert result.metadata.image.url.startswith('https://m.media-amazon.com/images/')
    assert result.metadata.rating.value == Decimal('4.2')
    assert result.metadata.rating.ratings_count == count
    if provider == 'amazon-scraper-api':
        assert result.metadata.reference_price.price.amount == Decimal('4999')
        assert result.metadata.reference_price.kind == 'LIST_PRICE'
    else:
        assert result.metadata.reference_price is None


@pytest.mark.parametrize('provider', ['amazon-scraper-api', 'clair'])
def test_explicit_unavailable_with_null_prices_is_a_success_not_an_error(provider):
    result = mapped(provider, fixture(provider, 'unavailable'),
                    identity=ProductIdentity('amazon-in', 'B0DRD8D59Z'))
    assert result.successful and result.availability == Availability.UNAVAILABLE
    assert result.price is None and result.metadata.reference_price is None
    assert result.comparison.location_verified is (provider == 'clair')


@pytest.mark.parametrize('provider', ['amazon-scraper-api', 'clair'])
@pytest.mark.parametrize('field,value', [
    ('asin', 'B0DRD8D59Z'), ('asin', None), ('asin', 'b0gqtshllr'),
    ('title', ''), ('title', 'x' * 513), ('title', 'unsafe\x00name'),
    ('currency', 'USD'), ('currency', None), ('price', -1), ('price', True),
    ('price', '4013'), ('price', Decimal('NaN')), ('price', Decimal('Infinity')),
    ('price', Decimal('1.001')), ('price', Decimal('1e1000')),
])
def test_invalid_identity_name_current_price_or_currency_becomes_unknown(provider, field, value):
    payload = fixture(provider)
    product(provider, payload)[field] = value
    unknown(mapped(provider, payload))


@pytest.mark.parametrize('provider', ['amazon-scraper-api', 'clair'])
@pytest.mark.parametrize('state', [None, True, '', 'Usually ships soon', 'In stock. Currently unavailable.',
                                    'Not in stock', 'In stock at a different location'])
def test_availability_requires_explicit_unambiguous_supported_evidence(provider, state):
    payload = fixture(provider)
    product(provider, payload)['stock' if provider == 'amazon-scraper-api' else 'availability'] = state
    unknown(mapped(provider, payload), 'UNKNOWN_AVAILABILITY')


@pytest.mark.parametrize('provider', ['amazon-scraper-api', 'clair'])
def test_missing_price_stays_missing_even_for_available_stock(provider):
    payload = fixture(provider)
    item = product(provider, payload)
    item['price'] = item['currency'] = None
    if provider == 'amazon-scraper-api':
        item['price_buybox'] = item['price_strikethrough'] = None
    else:
        item['price_text'] = None
    result = mapped(provider, payload)
    assert result.availability == Availability.AVAILABLE and result.price is None


@pytest.mark.parametrize('provider', ['amazon-scraper-api', 'clair'])
@pytest.mark.parametrize('value', [None, -1, True, '4999', Decimal('NaN'), Decimal('Infinity'), 1])
def test_absent_or_unusable_reference_cannot_invent_a_discount(provider, value):
    payload = fixture(provider)
    product(provider, payload)['price_strikethrough' if provider == 'amazon-scraper-api' else 'original_price'] = value
    result = mapped(provider, payload)
    assert result.availability == Availability.AVAILABLE
    assert result.metadata.reference_price is None


def test_reference_uses_only_displayed_list_input_not_highest_price_or_reported_percent():
    payload = fixture('amazon-scraper-api')
    payload['price_strikethrough'] = None
    payload['highest_price'] = 999999
    payload['discount_percentage'] = 99
    assert mapped('amazon-scraper-api', payload).metadata.reference_price is None
    payload = fixture('clair')
    payload['product']['original_price'] = 4999
    payload['product']['original_price_text'] = '₹4,999.00'
    assert mapped('clair', payload).metadata.reference_price.price.amount == Decimal('4999')


@pytest.mark.parametrize('provider', ['amazon-scraper-api', 'clair'])
@pytest.mark.parametrize('image', ['http://m.media-amazon.com/images/x.jpg',
    'https://evil.invalid/x.jpg', 'https://m.media-amazon.com/images/../x.jpg',
    'https://m.media-amazon.com/images/x.svg', 'https://m.media-amazon.com/images/x.jpg?secret=x'])
def test_invalid_images_are_omitted_without_changing_valid_stock(provider, image):
    payload = fixture(provider)
    item = product(provider, payload)
    item['images' if provider == 'amazon-scraper-api' else 'image_url'] = [image] if provider == 'amazon-scraper-api' else image
    result = mapped(provider, payload)
    assert result.availability == Availability.AVAILABLE and result.metadata.image is None


@pytest.mark.parametrize('location', [None, '', 'Kolkata', 'Kolkata 560001',
    'Requested 700001; delivered 560001', 'X700001Y', 'Kolkata 1700001',
    '<span>700001</span>', 'Kolkata\x00700001', 700001])
def test_clair_query_echo_alone_cannot_verify_a_pin(location):
    payload = fixture('clair')
    payload['product']['delivery_location'] = location
    unknown(mapped('clair', payload))


@pytest.mark.parametrize('section,field,value', [
    ('query', 'asin', 'B0DRD8D59Z'), ('query', 'zip_code', '560001'),
    ('query', 'zip_code', 700001), ('query', 'country', 'us'),
    (None, 'engine', 'other'), (None, 'family', 'search'),
])
def test_clair_query_marketplace_and_product_evidence_must_agree(section, field, value):
    payload = fixture('clair')
    (payload[section] if section else payload)[field] = value
    unknown(mapped('clair', payload))


def test_general_and_pin_specific_modes_are_never_promoted_or_cross_provider_mixed():
    a = mapped('amazon-scraper-api')
    c = mapped('clair')
    assert a.comparison_key != c.comparison_key and not a.comparison.location_verified
    unknown(mapped('amazon-scraper-api', context=offer('clair')), 'UNSUPPORTED_IDENTIFIER')
    unknown(mapped('clair', context=offer('amazon-scraper-api')), 'UNSUPPORTED_IDENTIFIER')


@pytest.mark.parametrize('provider', ['amazon-scraper-api', 'clair'])
@pytest.mark.parametrize('payload', [[], {}, {'error': 'private provider detail'}, {'success': False}])
def test_bad_or_error_payloads_return_sanitized_unknown(provider, payload):
    result = mapped(provider, payload)
    unknown(result)
    assert 'private' not in result.error.message


def test_conflicting_structured_or_displayed_current_prices_fail_closed():
    payload = fixture('amazon-scraper-api')
    payload['price_buybox'] = 4014
    unknown(mapped('amazon-scraper-api', payload))
    payload = fixture('clair')
    payload['product']['price_text'] = '₹4,013.00'
    unknown(mapped('clair', payload))


@pytest.mark.parametrize('provider', ['amazon-scraper-api', 'clair'])
def test_invalid_optional_rating_is_missing_not_a_reason_to_infer_stock(provider):
    payload = fixture(provider)
    product(provider, payload)['rating'] = 7
    result = mapped(provider, payload)
    assert result.availability == Availability.AVAILABLE
    assert result.metadata.rating is None


@pytest.mark.parametrize('provider', ['amazon-scraper-api', 'clair'])
def test_excessive_attempt_age_is_not_relabelled_as_a_fresh_observation(provider):
    unknown(mapped(provider, completed_at=NOW + timedelta(seconds=21)), 'TIMEOUT')


@pytest.mark.parametrize('location', ['Not delivering to 700001', 'Requested PIN 700001',
    'Kolkata 700001 unavailable', "Can't deliver to 700001", "Doesn't ship to 700001",
    'Undeliverable 700001'])
def test_negated_or_request_echo_delivery_text_is_not_verified_location(location):
    payload = fixture('clair')
    payload['product']['delivery_location'] = location
    unknown(mapped('clair', payload))
