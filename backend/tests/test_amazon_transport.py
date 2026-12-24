"""Offline response/HTTP boundary tests: never open a provider connection."""
from dataclasses import FrozenInstanceError
from decimal import Decimal
import socket

import pytest


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def denied(*args, **kwargs):
        pytest.fail('An offline adapter attempted network or DNS access')
    monkeypatch.setattr(socket, 'create_connection', denied)
    monkeypatch.setattr(socket, 'getaddrinfo', denied)
    monkeypatch.setattr(socket.socket, 'connect', denied)


def response(body=b'{"price":4013.25}', **changes):
    from backend.app.providers.amazon.transport import HTTPResponse
    return HTTPResponse(body=body, **changes)


def test_decimal_json_and_bounded_offline_replay():
    from backend.app.providers.amazon.transport import OfflineTransport, decode_response
    transport = OfflineTransport([response()])
    raw = transport.exchange(None)
    assert decode_response(raw)['price'] == Decimal('4013.25')
    with pytest.raises(Exception, match='OFFLINE_RESPONSE_EXHAUSTED'):
        transport.exchange(None)


@pytest.mark.parametrize('body', [b'', b'[]', b'null', b'<html>blocked</html>',
    b'{"price":NaN}', b'{"price":Infinity}', b'{"asin":"A","asin":"B"}',
    b'\xff', b'{"x":' + b'[' * 24 + b'0' + b']' * 24 + b'}'])
def test_malformed_or_ambiguous_json_cannot_be_evidence(body):
    from backend.app.providers.amazon.transport import TransportFailure, decode_response
    with pytest.raises(TransportFailure):
        decode_response(response(body))


@pytest.mark.parametrize('changes', [
    {'body': b' ' * (512 * 1024 + 1)}, {'content_type': 'text/html'},
    {'content_type': 'application/json; charset=latin1'}, {'redirected': True},
    {'elapsed_seconds': 21}, {'elapsed_seconds': float('nan')},
    {'elapsed_seconds': -1}, {'content_encoding': 'gzip'}, {'status': True},
])
def test_size_encoding_redirect_and_deadline_limits_fail_closed(changes):
    from backend.app.providers.amazon.transport import TransportFailure, decode_response
    with pytest.raises(TransportFailure):
        decode_response(response(**changes))


@pytest.mark.parametrize('status,code,retryable', [
    (504, 'TIMEOUT', True), (408, 'TIMEOUT', True),
    (429, 'TEMPORARY_FAILURE', True), (500, 'TEMPORARY_FAILURE', True),
    (402, 'TEMPORARY_FAILURE', False), (401, 'TEMPORARY_FAILURE', False),
    (403, 'TEMPORARY_FAILURE', False), (404, 'PRODUCT_NOT_FOUND', False),
    (302, 'INVALID_DATA', False),
])
def test_http_errors_never_masquerade_as_unavailable(status, code, retryable):
    from backend.app.providers.amazon.transport import TransportFailure, decode_response
    with pytest.raises(TransportFailure) as caught:
        decode_response(response(status=status, body=b'private upstream detail'))
    assert caught.value.code == code and caught.value.retryable is retryable
    assert 'private' not in str(caught.value)


@pytest.mark.parametrize('candidate', [
    'http://amazonscraperapi.com/product',
    'https://amazonscraperapi.com.evil.invalid/product',
    'https://user@amazonscraperapi.com/product',
    'https://amazonscraperapi.com:443/product',
    'https://amazonscraperapi.com./product',
    'https://127.0.0.1/product', 'https://localhost/product',
    'https://amazonscraperapi.com/other',
    'https://amazonscraperapi.com/product?url=https://amazon.in',
    'https://amazonscraperapi.com/product#fragment',
    'https://amazonscraperapi.com/%70roduct',
    'https://amazonscraperapi.com/../product',
])
def test_future_destination_requires_exact_reviewed_https_route(candidate):
    from backend.app.providers.amazon.transport import TransportFailure, validate_destination
    with pytest.raises(TransportFailure):
        validate_destination('amazon-scraper-api', candidate,
                             approved_endpoint='https://amazonscraperapi.com/product')


def test_destination_policy_has_no_implicit_or_cross_provider_approval():
    from backend.app.providers.amazon.transport import TransportFailure, validate_destination
    # /product is a synthetic policy-test route, not a verified vendor endpoint.
    validate_destination('clair', 'https://clair.im/product',
                         approved_endpoint='https://clair.im/product')
    with pytest.raises(TransportFailure):
        validate_destination('clair', 'https://clair.im/product')
    with pytest.raises(TransportFailure):
        validate_destination('clair', 'https://amazonscraperapi.com/product',
                             approved_endpoint='https://amazonscraperapi.com/product')


def test_limits_cannot_enable_redirects_retries_env_proxies_or_insecure_tls():
    from backend.app.providers.amazon.transport import LIMITS
    with pytest.raises(FrozenInstanceError):
        LIMITS.verify_tls = False
    assert not LIMITS.follow_redirects and not LIMITS.trust_environment
    assert LIMITS.max_attempts == 1 and LIMITS.connect_seconds < LIMITS.total_seconds
