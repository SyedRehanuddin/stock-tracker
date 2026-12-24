"""Bounded transport contracts and in-memory replay. No active network transport.

R4 must review exact vendor routes, authentication and streaming enforcement before
adding any live client. There are no approved routes, credentials or environment
lookups here. Adapters accept only the concrete OfflineTransport, never an arbitrary
implementation of HTTPTransport. Protocol conformance is not permission to send.
"""
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
import json
import math
import re
from threading import Lock
from typing import Protocol
from urllib.parse import urlsplit

from ..models import ErrorCode, OfferContext, ProductIdentity
from ...products.normalization import normalize_amazon_in_product
from .response_diagnostics import ResponseRejection


@dataclass(frozen=True)
class HTTPLimits:
    connect_seconds: int = 5
    read_seconds: int = 15
    total_seconds: int = 20
    max_response_bytes: int = 512 * 1024
    follow_redirects: bool = False
    verify_tls: bool = True
    trust_environment: bool = False
    max_attempts: int = 1

    def __post_init__(self):
        for value, ceiling in ((self.connect_seconds, 10), (self.read_seconds, 60), (self.total_seconds, 90)):
            if type(value) not in {int, float} or not math.isfinite(value) or not 0.05 <= value <= ceiling:
                raise ValueError('Finite bounded HTTP deadlines required')
        if (max(self.connect_seconds, self.read_seconds) > self.total_seconds
                or type(self.max_response_bytes) is not int or not 1 <= self.max_response_bytes <= 512*1024
                or self.follow_redirects is not False or self.verify_tls is not True
                or self.trust_environment is not False or type(self.max_attempts) is not int
                or self.max_attempts != 1):
            raise ValueError('Fixed secure single-attempt HTTP policy required')


LIMITS = HTTPLimits()
_HOSTS = {'amazon-scraper-api': 'amazonscraperapi.com', 'clair': 'clair.im'}
CLAIR_ENDPOINT = 'https://api.clair.im/v1/amazon/product'


class TransportFailure(RuntimeError):
    """Only static codes cross this boundary, never response bodies or URLs."""

    def __init__(self, code=ErrorCode.INVALID_DATA, retryable=False, *, rejection=None):
        if rejection is not None and type(rejection) is not ResponseRejection:
            raise ValueError('A static response rejection code is required')
        self.code = code
        self.retryable = retryable
        self.rejection = rejection
        super().__init__(code.value)


def validate_destination(provider_id, candidate, *, approved_endpoint=None):
    """Future-client preflight, not a route registry or network operation.

    Exact paths must be reviewed separately. No endpoint is implicitly approved;
    query parameters/credentials/redirect destinations cannot enter this argument.
    Additional API subdomains require explicit review, not wildcard matching.
    """
    try:
        if (provider_id not in _HOSTS or not isinstance(candidate, str)
                or not isinstance(approved_endpoint, str) or candidate != approved_endpoint
                or len(candidate) > 512 or any(not 33 <= ord(c) <= 126 for c in candidate)):
            raise ValueError()
        # Published Clair contract only; retain all strict input checks above.
        # This neither registers nor enables HTTP.
        if provider_id == 'clair' and candidate == CLAIR_ENDPOINT:
            return
        parsed = urlsplit(candidate)
        if (parsed.scheme != 'https' or parsed.netloc != _HOSTS[provider_id]
                or parsed.query or parsed.fragment or not parsed.path.startswith('/')
                or not re.fullmatch(r'/[A-Za-z0-9/_-]*', parsed.path)):
            raise ValueError()
    except (ValueError, TypeError):
        raise TransportFailure() from None


@dataclass(frozen=True)
class ProductRequest:
    """Structured request intent, with no caller URL, headers or secret fields."""

    provider_id: str
    identity: ProductIdentity
    context: OfferContext
    country: str = 'in'

    def __post_init__(self):
        if (not isinstance(self.provider_id, str) or self.provider_id not in _HOSTS
                or not isinstance(self.identity, ProductIdentity)
                or self.identity.namespace != 'amazon-in'
                or normalize_amazon_in_product(self.identity.product_id).identity != self.identity
                or not isinstance(self.context, OfferContext) or self.context.tracking is None
                or any(value is not None for value in (self.context.seller_id,
                    self.context.condition, self.context.delivery_region)) or self.country != 'in'):
            raise ValueError('Canonical Amazon India product and supported explicit scope required')


@dataclass(frozen=True)
class HTTPResponse:
    body: bytes
    status: int = 200
    content_type: str = 'application/json'
    content_encoding: str = 'identity'
    redirected: bool = False
    elapsed_seconds: float = 0.0
    received_at: datetime | None = None
    # Offline response diagnostics only; never request headers or credentials.
    # Preserve duplicates for validation and keep them out of repr/error output.
    headers: tuple[tuple[str, str], ...] = field(default=(), repr=False)


class HTTPTransport(Protocol):
    def exchange(self, request: ProductRequest) -> HTTPResponse:
        """Future contract: enforce LIMITS while streaming, not after buffering.

        Resolve only a reviewed exact provider route; TLS verification required,
        no redirects, environment proxies, automatic retries or arbitrary URL input.
        Measure a monotonic total deadline including all reads; bound decoded bytes.
        Return one response or a static TransportFailure. R3B has NO live executor.
        """
        ...


class OfflineFailure(StrEnum):
    TIMEOUT = 'TIMEOUT'
    FAILURE = 'FAILURE'


class OfflineTransport:
    """Replay injected response data in memory; contains no executable callbacks.

    Exact-type checks at the adapter boundary reject live clients and subclasses.
    This is an offline evidence harness, not an application-configurable transport.
    """

    __slots__ = ('_responses', '_lock')

    def __init__(self, responses):
        values = tuple(responses)
        if not values or not all(type(value) is HTTPResponse or isinstance(value, OfflineFailure)
                                 for value in values):
            raise ValueError('Explicit offline response data required')
        self._responses = deque(values)
        self._lock = Lock()

    def exchange(self, request):
        with self._lock:
            if not self._responses:
                raise RuntimeError('OFFLINE_RESPONSE_EXHAUSTED')
            response = self._responses.popleft()
        if response == OfflineFailure.TIMEOUT:
            raise TransportFailure(ErrorCode.TIMEOUT, True)
        if response == OfflineFailure.FAILURE:
            raise TransportFailure(ErrorCode.TEMPORARY_FAILURE, True)
        return response


def _pairs(values):
    result = {}
    for key, value in values:
        if key in result:
            raise ValueError('Duplicate field')
        result[key] = value
    return result


def _constant(value):
    raise ValueError('Non-finite JSON number')


def decode_response(response, *, limits=LIMITS):
    """Reject transport errors before interpreting product evidence."""
    if not isinstance(limits, HTTPLimits):
        raise TransportFailure()
    if type(response) is not HTTPResponse or type(response.status) is not int:
        raise TransportFailure()
    status = response.status
    if status in {408, 504}:
        raise TransportFailure(ErrorCode.TIMEOUT, True)
    if status == 404:
        raise TransportFailure(ErrorCode.PRODUCT_NOT_FOUND)
    if status == 429 or 500 <= status <= 599:
        raise TransportFailure(ErrorCode.TEMPORARY_FAILURE, True)
    if 400 <= status <= 499:
        raise TransportFailure(ErrorCode.TEMPORARY_FAILURE)
    if not 200 <= status <= 299:
        raise TransportFailure()
    try:
        if (response.redirected is not False or response.content_encoding != 'identity'
                or type(response.body) is not bytes or len(response.body) > limits.max_response_bytes
                or type(response.elapsed_seconds) not in {int, float}
                or not math.isfinite(response.elapsed_seconds) or response.elapsed_seconds < 0):
            raise ValueError()
        if response.elapsed_seconds > limits.total_seconds:
            raise TransportFailure(ErrorCode.TIMEOUT, True)
        if not isinstance(response.content_type, str):
            raise ValueError()
        media = response.content_type.lower().replace(' ', '')
        if media not in {'application/json', 'application/json;charset=utf-8'}:
            raise ValueError()
        payload = json.loads(response.body.decode('utf-8'), parse_float=Decimal,
                             parse_constant=_constant, object_pairs_hook=_pairs)
        if type(payload) is not dict:
            raise ValueError()
        pending = [(payload, 0)]
        nodes = 0
        while pending:
            item, depth = pending.pop()
            nodes += 1
            if depth > 16 or nodes > 10000:
                raise ValueError()
            if isinstance(item, (dict, list)):
                children = item.values() if isinstance(item, dict) else item
                pending.extend((child, depth + 1) for child in children)
        return payload
    except TransportFailure:
        raise
    except (ValueError, TypeError, RecursionError, OverflowError):
        raise TransportFailure() from None
