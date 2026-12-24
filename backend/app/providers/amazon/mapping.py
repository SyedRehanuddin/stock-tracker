"""Pure parsers for user-supplied partial Amazon.in response schemas.

No raw payload storage, I/O, historical prices, discounts or event generation.
Observed-at is local response receipt, NOT an invented upstream scrape timestamp.
Parser/receipt semantics are part of each explicit comparison baseline.
"""
from decimal import Decimal, InvalidOperation
import re
import unicodedata

from ..models import (
    Availability, ComparisonContext, CustomerRating, ErrorCode, Price,
    ProductImage, ProductMetadata, ProviderError, ReferencePrice,
    ReferencePriceKind, StockResult, TrackingMode, utc_datetime,
)
from .transport import HTTPLimits, LIMITS, ProductRequest
from ...products.normalization import normalize_amazon_in_product
from .response_diagnostics import ResponseRejection

BASELINES = {'amazon-scraper-api': 'asa-product-receipt-v1', 'clair': 'clair-pin-receipt-v1'}
_UNAVAILABLE = {
    'currently unavailable.', 'currently unavailable', 'out of stock', 'out of stock.',
    "currently unavailable. we don't know when or if this item will be back in stock.",
}


class _InvalidEvidence(ValueError):
    def __init__(self, code=ErrorCode.INVALID_DATA):
        self.code = code


def supported_scope(request):
    expected = TrackingMode.GENERAL if request.provider_id == 'amazon-scraper-api' else TrackingMode.PIN_SPECIFIC
    return request.context.tracking.mode == expected


def unknown_result(request, started_at, completed_at, code, retryable=False, *, rejection=None):
    if rejection is not None and type(rejection) is not ResponseRejection:
        raise ValueError('A static response rejection code is required')
    message=(rejection.value if request.provider_id=='amazon-scraper-api' and rejection is not None else
             'No confirmed product evidence from this offline adapter.')
    return StockResult(identity=request.identity, context=request.context,
        provider_id=request.provider_id, simulated=False, product_name=None,
        availability=Availability.UNKNOWN, check_started_at=started_at,
        check_completed_at=completed_at,
        error=ProviderError(code, message, retryable),
        comparison=ComparisonContext(request.provider_id, request.context.tracking,
                                     baseline_version=BASELINES[request.provider_id]))


def _text(value, limit):
    if (not isinstance(value, str) or not 1 <= len(value.strip()) <= limit
            or any(unicodedata.category(c) in {'Cc', 'Cf', 'Cs'} for c in value)):
        raise _InvalidEvidence()
    return value.strip()


def _number(value):
    if type(value) not in {int, float, Decimal}:
        raise ValueError()
    try:
        result = Decimal(str(value))
        if not result.is_finite():
            raise ValueError()
        return result
    except InvalidOperation:
        raise ValueError() from None


def _money(value):
    amount = _number(value)
    # Bounded currency precision, never rounding a provider's asserted current price.
    if not 0 <= amount <= Decimal('999999999999.99') or amount != amount.quantize(Decimal('.01')):
        raise ValueError()
    return Price(amount, 'INR', False)


def _display_price(text, price):
    if text is None:
        return
    if not isinstance(text, str) or price is None:
        raise ValueError()
    # Both western and Indian grouping are accepted, with explicit INR evidence.
    match = re.fullmatch(r'(?:₹|INR )((?:0|[1-9][0-9]*|[1-9][0-9]{0,2}(?:,[0-9]{3})+|'
                        r'[1-9][0-9]?(?:,[0-9]{2})*,[0-9]{3})(?:\.[0-9]{2})?)', text)
    if match is None or Decimal(match[1].replace(',', '')) != price.amount:
        raise ValueError()


def _state(value):
    if not isinstance(value, str):
        raise _InvalidEvidence(ErrorCode.UNKNOWN_AVAILABILITY)
    value = value.strip().casefold()
    if value in {'in stock', 'in stock.'} or re.fullmatch(
            r'only [1-9][0-9]{0,2} left in stock(?: - order soon| \(more on the way\))?\.?', value):
        return Availability.AVAILABLE
    if value in _UNAVAILABLE:
        return Availability.UNAVAILABLE
    raise _InvalidEvidence(ErrorCode.UNKNOWN_AVAILABILITY)


def _product(request, payload):
    if type(payload) is not dict:
        raise _InvalidEvidence()
    if payload.get('error') is not None or payload.get('success', True) is not True:
        raise _InvalidEvidence(ErrorCode.TEMPORARY_FAILURE)
    if request.provider_id == 'amazon-scraper-api':
        item = payload
    else:
        query = payload.get('query')
        item = payload.get('product')
        if (payload.get('engine') != 'amazon' or payload.get('family') != 'ecommerce'
                or type(query) is not dict or type(item) is not dict
                or query.get('country') != 'in' or query.get('zip_code') != request.context.tracking.pin):
            raise _InvalidEvidence()
        if query.get('asin') != request.identity.product_id:
            raise _InvalidEvidence(ErrorCode.IDENTITY_MISMATCH)
    if item.get('asin') != request.identity.product_id:
        raise _InvalidEvidence(ErrorCode.IDENTITY_MISMATCH)
    if request.provider_id == 'amazon-scraper-api':
        if item.get('asin_in_url') is not None and item['asin_in_url'] != request.identity.product_id:
            raise _InvalidEvidence(ErrorCode.IDENTITY_MISMATCH)
        source_url = item.get('url')
        if source_url is not None:
            if not isinstance(source_url,str) or not source_url.startswith('https://'):
                raise _InvalidEvidence()
            try:
                normalized = normalize_amazon_in_product(source_url)
            except ValueError:
                raise _InvalidEvidence() from None
            if normalized.identity != request.identity:
                raise _InvalidEvidence(ErrorCode.IDENTITY_MISMATCH)
    return item


def _pin(request, item):
    if request.provider_id != 'clair':
        return None  # General mode never asserts delivery-location verification.
    location = _text(item.get('delivery_location'), 256)
    # Recognize the observed place-name + PIN form, not arbitrary text containing
    # a requested PIN or an error/negation. Unknown formats need separate evidence.
    # Deliberately narrow English place-name form from the supplied excerpts;
    # sentences, contractions, markup and unverified localized formats fail closed.
    match = re.fullmatch(r'([A-Z][a-z]+(?:[ .-][A-Z][a-z]+){0,7}) ([1-9][0-9]{5})', location)
    if match is None:
        raise _InvalidEvidence()
    words = set(re.findall(r'\w+', match[1].casefold()))
    if words & {'not', 'no', 'unknown', 'unavailable', 'requested', 'request', 'pin',
                'zip', 'zipcode', 'pincode', 'failed', 'error', 'unable', 'cannot',
                'deliver', 'delivering', 'delivery', 'shipping', 'ship', 'unsupported',
                'available', 'different', 'undeliverable', 'unserviceable', 'out', 'coverage',
                'pending', 'invalid', 'denied', 'refused'}:
        raise _InvalidEvidence()
    if match[2] != request.context.tracking.pin:
        raise _InvalidEvidence()
    return match[2]


def _image(provider, item):
    values = item.get('images') if provider == 'amazon-scraper-api' else [item.get('image_url')]
    if not isinstance(values, list):
        return None
    for value in values[:16]:
        try:
            return ProductImage(value)
        except ValueError:
            continue
    return None


def _rating(provider, item):
    try:
        value = _number(item['rating']) if item.get('rating') is not None else None
        # reviews_count is ambiguous in the supplied ASA excerpt. Do not relabel
        # it as confirmed ratings_count or as a written-review count without proof.
        count = item.get('ratings_count') if provider == 'clair' else None
        if count is not None and (type(count) is not int or not 0 <= count <= 9223372036854775807):
            raise ValueError()
        return CustomerRating(value, count) if value is not None or count is not None else None
    except (ValueError, InvalidOperation):
        return None


def _reference(provider, item, current):
    field = 'price_strikethrough' if provider == 'amazon-scraper-api' else 'original_price'
    try:
        if item.get(field) is None or item.get('currency') != 'INR':
            return None
        price = _money(item[field])
        if current is not None and price.amount < current.amount:
            return None
        if provider == 'clair':
            _display_price(item.get('original_price_text'), price)
        # Displayed reference only: never MRP, recorded history or highest_price.
        return ReferencePrice(price, ReferencePriceKind.LIST_PRICE)
    except (ValueError, InvalidOperation):
        return None


def _map(provider, payload, identity, context, started_at, completed_at, received_at, limits=LIMITS):
    if not isinstance(limits, HTTPLimits):
        raise ValueError('Validated bounded decoding/mapping policy required')
    request = ProductRequest(provider, identity, context)
    started_at = utc_datetime(started_at, 'attempt start')
    completed_at = utc_datetime(completed_at, 'attempt completion')
    received_at = completed_at if received_at is None else utc_datetime(received_at, 'response receipt')
    if not started_at <= received_at <= completed_at:
        raise ValueError('Local response/attempt clock order is invalid')
    if not supported_scope(request):
        return unknown_result(request, started_at, completed_at, ErrorCode.UNSUPPORTED_IDENTIFIER)
    if (received_at - started_at).total_seconds() > limits.total_seconds:
        return unknown_result(request, started_at, completed_at, ErrorCode.TIMEOUT, True)
    try:
        item = _product(request, payload)
        name = _text(item.get('title'), 512)
        state = _state(item.get('stock' if provider == 'amazon-scraper-api' else 'availability'))
        verified_pin = _pin(request, item)
        currency = item.get('currency')
        if currency is not None and currency != 'INR':
            raise _InvalidEvidence()
        price = _money(item['price']) if item.get('price') is not None else None
        if price is not None and currency != 'INR':
            raise _InvalidEvidence()
        if provider == 'amazon-scraper-api':
            if item.get('price_buybox') is not None:
                buybox = _money(item['price_buybox'])
                if currency != 'INR' or price is not None and buybox.amount != price.amount:
                    raise _InvalidEvidence()
        else:
            _display_price(item.get('price_text'), price)
        image, reference, rating = _image(provider, item), _reference(provider, item, price), _rating(provider, item)
        metadata = ProductMetadata(image, reference, rating) if any((image, reference, rating)) else None
        return StockResult(identity=identity, context=context, provider_id=provider, simulated=False,
            product_name=name, availability=state, check_started_at=started_at,
            check_completed_at=completed_at, observed_at=received_at, price=price, metadata=metadata,
            comparison=ComparisonContext(provider, context.tracking, verified_pin, BASELINES[provider]))
    except _InvalidEvidence as error:
        return unknown_result(request, started_at, completed_at, error.code)
    except (ValueError, TypeError, InvalidOperation, OverflowError):
        return unknown_result(request, started_at, completed_at, ErrorCode.INVALID_DATA)


def amazon_scraper_result(payload, identity, context, *, started_at, completed_at, received_at=None, limits=LIMITS):
    return _map('amazon-scraper-api', payload, identity, context, started_at, completed_at, received_at, limits)


def clair_result(payload, identity, context, *, started_at, completed_at, received_at=None, limits=LIMITS):
    return _map('clair', payload, identity, context, started_at, completed_at, received_at, limits)
