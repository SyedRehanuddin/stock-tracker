"""Fictional ASIN-shaped text only; never retrieve a real Amazon product."""
from dataclasses import FrozenInstanceError

import pytest


@pytest.mark.parametrize('value', ['B0TEST0001', 'b0test0001', '  b0test0001  ', '0123456789'])
def test_direct_asin_has_typed_identity_without_existence_or_monitoring_claims(value):
    from backend.app.products.normalization import normalize_amazon_in_product
    from backend.app.providers.models import ProductIdentity
    result = normalize_amazon_in_product(value)
    asin = '0123456789' if value == '0123456789' else 'B0TEST0001'
    assert result.identity == ProductIdentity('amazon-in', asin)
    assert result.canonical_url == 'https://www.amazon.in/dp/' + asin
    assert result.input_type == 'asin'
    assert result.validation_status == 'syntax_only'
    assert result.verified_product is False and result.monitoring_enabled is False
    with pytest.raises(FrozenInstanceError):
        result.monitoring_enabled = True


@pytest.mark.parametrize('value', ['', '   ', 'B0TEST001', 'B0TEST00011', 'B0TEST00-1',
    'B0TEST00_1', 'B0TEST00\u0661', 'B0TEST00\u212a', 'Ｂ0TEST0001', None, 1234567890, b'B0TEST0001'])
def test_malformed_direct_identifiers_have_static_safe_errors(value):
    from backend.app.products.normalization import normalize_amazon_in_product, NormalizationError
    with pytest.raises(NormalizationError) as error:
        normalize_amazon_in_product(value)
    assert str(error.value) == 'Unsupported Amazon India product input.'
    assert error.value.__cause__ is None


@pytest.mark.parametrize('value', [
    'https://www.amazon.in/dp/B0TEST0001',
    'https://amazon.in/dp/b0test0001',
    'HTTPS://WWW.AMAZON.IN/dp/B0TEST0001/',
    'https://m.amazon.in/dp/B0TEST0001',
    'https://www.amazon.in/gp/product/B0TEST0001',
    'https://amazon.in/gp/product/b0test0001/',
    'https://m.amazon.in/gp/aw/d/B0TEST0001',
    'https://www.amazon.in/gp/aw/d/B0TEST0001/',
    'https://www.amazon.in/Fictional-Test-Item/dp/B0TEST0001',
    'https://www.amazon.in/Fictional_Test.Item~1/dp/B0TEST0001/',
    'https://www.amazon.in/dp/B0TEST0001/ref=fictional_test',
    'https://www.amazon.in/gp/product/B0TEST0001/ref=fictional_test/',
    'https://www.amazon.in/Fictional-Item/dp/B0TEST0001/ref=fictional_test',
    'https://www.amazon.in/dp/B0TEST0001?tag=fictional-21&ref=fictional',
    'https://www.amazon.in/dp/B0TEST0001?linkCode=ll1&linkId=fictional&camp=1&creative=2',
    'https://www.amazon.in/dp/B0TEST0001?utm_source=fictional&utm_medium=test&utm_campaign=some%20test',
    'https://www.amazon.in/dp/B0TEST0001?utm_term=sample&utm_content=&ref_=fictional',
    'https://www.amazon.in/dp/B0TEST0001#customerReviews',
    'https://www.amazon.in/dp/B0TEST0001?tag=fictional-21#customer%20reviews',
    '  https://www.amazon.in/dp/b0test0001?tag=fictional-21  ',
])
def test_supported_links_share_one_identity_without_retaining_tracking(value):
    from backend.app.products.normalization import normalize_amazon_in_product
    from backend.app.providers.models import ProductIdentity
    result = normalize_amazon_in_product(value)
    assert result.identity == ProductIdentity('amazon-in', 'B0TEST0001')
    assert result.canonical_url == 'https://www.amazon.in/dp/B0TEST0001'
    assert result.input_type == 'url'
    assert result.validation_status == 'syntax_only'
    assert result.verified_product is result.monitoring_enabled is False
    assert not hasattr(result, 'original_input') and not hasattr(result, 'context')
    assert normalize_amazon_in_product(result.canonical_url) == result


@pytest.mark.parametrize('value', [
    'http://www.amazon.in/dp/B0TEST0001', 'ftp://amazon.in/dp/B0TEST0001',
    'file:///dp/B0TEST0001', 'data:text/plain,B0TEST0001', 'javascript:B0TEST0001',
    '//www.amazon.in/dp/B0TEST0001', 'www.amazon.in/dp/B0TEST0001',
    'https://example.invalid/dp/B0TEST0001',
    'https://amazon.in.evil.example/dp/B0TEST0001',
    'https://evilamazon.in/dp/B0TEST0001', 'https://www.amazon.com/dp/B0TEST0001',
    'https://smile.amazon.in/dp/B0TEST0001', 'https://www.m.amazon.in/dp/B0TEST0001',
    'https://amzn.in/fictional', 'https://amzn.to/fictional',
    'https://localhost/dp/B0TEST0001', 'https://127.0.0.1/dp/B0TEST0001',
    'https://[::1]/dp/B0TEST0001', 'https://[broken/dp/B0TEST0001',
    'https://amazon.in./dp/B0TEST0001', 'https://amazon.in:443/dp/B0TEST0001',
    'https://amazon.in:80/dp/B0TEST0001', 'https://amazon.in:/dp/B0TEST0001',
    'https://amazon.in:invalid/dp/B0TEST0001',
    'https://user@amazon.in/dp/B0TEST0001', 'https://user:password@amazon.in/dp/B0TEST0001',
    'https://amazon.in@evil.example/dp/B0TEST0001',
    'https://evil.example@amazon.in/dp/B0TEST0001',
    'https://www.amaz\u043en.in/dp/B0TEST0001',
    'https://www.amazon\uff0ein/dp/B0TEST0001',
    'https://www.xn--amazon-example.in/dp/B0TEST0001',
    'https://www.%61mazon.in/dp/B0TEST0001',
    'https://www.amazon.in', 'https://www.amazon.in/',
    'https://www.amazon.in/dp/', 'https://www.amazon.in/dp/B0TEST001',
    'https://www.amazon.in/dp/B0TEST00011', 'https://www.amazon.in/dp/B0TEST00_1',
    'https://www.amazon.in/s?k=B0TEST0001', 'https://www.amazon.in/gp/cart/view.html',
    'https://www.amazon.in/ap/signin', 'https://www.amazon.in/b/B0TEST0001',
    'https://www.amazon.in/gp/aw/ol/B0TEST0001',
    'https://www.amazon.in/a/b/dp/B0TEST0001',
    'https://www.amazon.in/dp/B0TEST0001/dp/B0TEST0002',
    'https://www.amazon.in/B0TEST0002/dp/B0TEST0001',
    'https://www.amazon.in/gp/dp/B0TEST0001',
    'https://www.amazon.in/dp/B0TEST0001/extra',
    'https://www.amazon.in/dp/B0TEST0001//',
    'https://www.amazon.in/./dp/B0TEST0001',
    'https://www.amazon.in/../dp/B0TEST0001',
    'https://www.amazon.in/dp%2fB0TEST0001',
    'https://www.amazon.in/dp/B0TEST0001%2Fextra',
    'https://www.amazon.in/dp/B0TEST0001%5c',
    'https://www.amazon.in/dp/%420TEST0001',
    'https://www.amazon.in/dp/B0TEST0001%ZZ',
    'https://www.amazon.in/Fictional%20Item/dp/B0TEST0001',
    'https://www.amazon.in\\@evil.example/dp/B0TEST0001',
    'https://www.amazon.in/dp/B0TEST0001\\extra',
    'https://www.amazon.in/dp/B0TEST0001?url=https://amazon.in/dp/B0TEST0002',
    'https://example.invalid/?url=https://amazon.in/dp/B0TEST0001',
    'https://www.amazon.in/dp/B0TEST0001?tag=https%3A%2F%2Fevil.example',
    'https://www.amazon.in/dp/B0TEST0001#https%3A%2F%2Fevil.example',
    'https://www.amazon.in/dp/B0TEST0001?smid=fictional-seller',
    'https://www.amazon.in/dp/B0TEST0001?m=fictional-seller',
    'https://www.amazon.in/dp/B0TEST0001?condition=used',
    'https://www.amazon.in/dp/B0TEST0001?asin=B0TEST0002',
    'https://www.amazon.in/dp/B0TEST0001?ASIN=B0TEST0002',
    'https://www.amazon.in/dp/B0TEST0001?th=1',
    'https://www.amazon.in/dp/B0TEST0001?tag=x&tag=y',
    'https://www.amazon.in/dp/B0TEST0001?TAG=x',
    'https://www.amazon.in/dp/B0TEST0001?tag',
    'https://www.amazon.in/dp/B0TEST0001?tag=x&&ref=y',
    'https://www.amazon.in/dp/B0TEST0001?tag=x;smid=seller',
    'https://www.amazon.in/dp/B0TEST0001?tag=%',
    'https://www.amazon.in/dp/B0TEST0001?tag=%0G',
    'https://www.amazon.in/dp/B0TEST0001?tag=%FF',
    'https://www.amazon.in/dp/B0TEST0001?tag=%252f',
    'https://www.amazon.in/dp/B0TEST0001?%74ag=x',
    'https://www.amazon.in/dp/B0TEST0001#bad%',
    'https://www.amazon.in/dp/B0TEST0001#bad%0Afragment',
    '\nB0TEST0001', 'B0TEST0001\t', '\u00a0B0TEST0001', 'B0TEST0001\u200b',
    '\thttps://www.amazon.in/dp/B0TEST0001',
    'https://www.amazon.in/\ndp/B0TEST0001',
    'https://www.amazon.in/dp/B0TEST0001\r\n',
    'https://www.amazon.in/dp/B0 TEST0001',
    'https://www.amazon.in/dp/B0TEST0001?tag=' + 'x' * 257,
    'https://www.amazon.in/dp/B0TEST0001#' + 'x' * 257,
    'https://www.amazon.in/dp/B0TEST0001?tag=' + 'x' * 2048,
    ' ' * 2048 + 'B0TEST0001',
])
def test_unsafe_ambiguous_or_unsupported_text_is_rejected_without_echo(value):
    from backend.app.products.normalization import normalize_amazon_in_product, NormalizationError
    with pytest.raises(NormalizationError) as error:
        normalize_amazon_in_product(value)
    assert str(error.value) == 'Unsupported Amazon India product input.'
    assert repr(error.value) == "NormalizationError('Unsupported Amazon India product input.')"


@pytest.mark.parametrize('control', [chr(i) for i in range(32)] + [chr(127)])
def test_controls_are_rejected_before_urlsplit_can_strip_them(control):
    from backend.app.products.normalization import normalize_amazon_in_product, NormalizationError
    for value in (control + 'https://amazon.in/dp/B0TEST0001',
        'https://amazon.in/dp/B0TEST0001?tag=x' + control,
        'https://amazon.in/dp/B0TEST0001?tag=%' + format(ord(control), '02X')):
        with pytest.raises(NormalizationError):
            normalize_amazon_in_product(value)


def test_provider_identity_equality_keeps_marketplace_and_offer_context_separate():
    from backend.app.products.normalization import normalize_amazon_in_product
    from backend.app.providers.models import ProductIdentity, OfferContext
    direct = normalize_amazon_in_product('b0test0001')
    url = normalize_amazon_in_product('https://amazon.in/gp/product/B0TEST0001')
    assert direct.identity == url.identity == ProductIdentity('amazon-in', 'B0TEST0001')
    assert direct.identity != ProductIdentity('mock', 'B0TEST0001')
    assert (direct.identity, OfferContext(seller_id='fictional-a')) != (
        url.identity, OfferContext(seller_id='fictional-b'))
    assert OfferContext() != OfferContext(delivery_region='fictional-region')


def test_normalization_never_uses_network_dns_database_or_provider(monkeypatch, caplog):
    import socket
    import urllib.request
    import http.client
    import sqlalchemy
    from backend.app.providers.mock import MockStockProvider
    from backend.app.products.normalization import normalize_amazon_in_product, NormalizationError
    def denied(*args, **kwargs):
        raise AssertionError('Normalization attempted forbidden I/O')
    for target, name in [(socket, 'getaddrinfo'), (socket, 'gethostbyname'),
        (socket, 'create_connection'), (socket.socket, 'connect'),
        (urllib.request, 'urlopen'), (http.client.HTTPConnection, 'connect'),
        (sqlalchemy, 'create_engine'), (MockStockProvider, 'check')]:
        monkeypatch.setattr(target, name, denied)
    for value in ('B0TEST0001', 'https://amazon.in/dp/B0TEST0001?tag=fictional-21',
        'https://m.amazon.in/gp/aw/d/B0TEST0001#reviews'):
        assert normalize_amazon_in_product(value).identity.product_id == 'B0TEST0001'
    with pytest.raises(NormalizationError):
        normalize_amazon_in_product('https://amzn.in/private-input-not-to-log')
    assert not caplog.records


def test_second_asin_token_in_title_prefix_is_ambiguous():
    from backend.app.products.normalization import normalize_amazon_in_product, NormalizationError
    with pytest.raises(NormalizationError):
        normalize_amazon_in_product('https://amazon.in/Fictional-B0TEST0002-Item/dp/B0TEST0001')


def test_input_size_bound_is_applied_before_trimming():
    from backend.app.products.normalization import normalize_amazon_in_product, NormalizationError
    assert normalize_amazon_in_product(' ' * 2038 + 'B0TEST0001').identity.product_id == 'B0TEST0001'
    with pytest.raises(NormalizationError):
        normalize_amazon_in_product(' ' * 2039 + 'B0TEST0001')


def test_normalized_amazon_identity_cannot_advance_mock_provider_scripts():
    from backend.app.products.normalization import normalize_amazon_in_product
    from backend.app.providers.mock import MockStockProvider, ORBIT_MOUSE
    from backend.app.providers.models import OfferContext, ErrorCode, Availability
    from backend.app.watchlist.catalog import resolve, catalog
    provider = MockStockProvider()
    amazon = normalize_amazon_in_product('B0TEST0001').identity
    outcome = provider.check(amazon, OfferContext())
    assert outcome.error.code == ErrorCode.UNSUPPORTED_IDENTIFIER
    assert outcome.availability == Availability.UNKNOWN and outcome.price is None
    assert resolve(amazon, OfferContext()) is None
    assert {(p.namespace, p.product_id) for p in catalog()} == {
        ('mock', 'SIM-ORBIT-MOUSE'), ('mock', 'SIM-NEBULA-KEYBOARD'), ('mock', 'SIM-COMET-BEACON')}
    assert [provider.check(ORBIT_MOUSE).availability for _ in range(3)] == [
        Availability.UNAVAILABLE, Availability.UNAVAILABLE, Availability.AVAILABLE]
