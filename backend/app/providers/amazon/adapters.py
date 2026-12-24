"""StockProvider-compatible OFFLINE adapters with the R3A transaction protocol.

No environment/configuration, credentials, DB engines or HTTP clients are created.
Default instances are disabled. Only exact in-memory OfflineTransport instances
can execute. R4 must separately review a live transport and bind the actual
QuotaLedger; passing an arbitrary HTTPTransport is deliberately rejected today.
"""
from typing import Protocol
from uuid import UUID, uuid4

from ..base import utc_now
from ..models import ErrorCode, OfferContext, utc_datetime
from ...quotas.domain import PROVIDERS, Receipt, State
from .mapping import amazon_scraper_result, clair_result, supported_scope, unknown_result
from .transport import HTTPResponse, OfflineTransport, ProductRequest, TransportFailure, decode_response


class QuotaProtocol(Protocol):
    """Existing QuotaLedger API; offline tests substitute only its persistence."""

    def reserve(self, provider, key) -> Receipt: ...
    def begin_dispatch(self, provider, key) -> bool: ...
    def settle(self, provider, key, outcome, *, not_sent=False) -> Receipt: ...


def _receipt_valid(row, provider, key, state):
    return (type(row) is Receipt and isinstance(row.id, UUID) and isinstance(row.window_id, UUID)
            and row.provider_id == provider and row.request_id == key
            and row.billing_unit == 'LEGACY_UNITS'
            and type(row.units) is int and row.units == PROVIDERS[provider][1]
            and row.state is state and type(row.replayed) is bool)


class _OfflineAdapter:
    simulated = False

    def __init__(self, *, transport=None, ledger: QuotaProtocol | None = None,
                 clock=utc_now, request_ids=uuid4):
        if transport is not None and type(transport) is not OfflineTransport:
            raise ValueError('Only concrete in-memory offline transport is accepted in R3B')
        if not callable(clock) or not callable(request_ids):
            raise ValueError('Trusted clock and request identity factory required')
        self._transport, self._ledger = transport, ledger
        self._clock, self._request_ids = clock, request_ids

    def check(self, identity, context=OfferContext()):
        return self._check(identity, context, claimed_key=None)

    def check_claimed(self, identity, context, *, request_id):
        """Explicit R4B offline path: reuse an unsent RESERVED job identity.

        Replayed UNCERTAIN/CHARGED receipts still fail. The job-bound ledger must
        fence intent, then return exactly True from committed begin_dispatch.
        The original StockProvider.check replay-denial contract stays unchanged.
        """
        if not isinstance(request_id, UUID):
            raise ValueError('Server-owned job request identity required')
        return self._check(identity, context, claimed_key=request_id)

    def _billing_result(self, response):
        charged = (type(response) is HTTPResponse and type(response.status) is int
                   and 200 <= response.status <= 299)
        return (State.CHARGED if charged else State.UNCERTAIN), None

    def _check(self, identity, context, *, claimed_key):
        request = ProductRequest(self.provider_id, identity, context)
        started = utc_datetime(self._clock(), 'attempt start')

        def failure(code=ErrorCode.TEMPORARY_FAILURE, retryable=False):
            return unknown_result(request, started, self._clock(), code, retryable)

        if not supported_scope(request):
            return failure(ErrorCode.UNSUPPORTED_IDENTIFIER)
        if type(self._transport) is not OfflineTransport or self._ledger is None:
            return failure()
        key = self._request_ids() if claimed_key is None else claimed_key
        if not isinstance(key, UUID):
            raise ValueError('Server-generated UUID request identity required')
        try:
            reserved = self._ledger.reserve(self.provider_id, key)
            if (not _receipt_valid(reserved, self.provider_id, key, State.RESERVED)
                    or (claimed_key is None and reserved.replayed is not False)):
                return failure()
            # R3A returns True only AFTER committing UNCERTAIN billing. Never send
            # on False, a truthy non-bool, an exception or an ambiguous commit.
            if self._ledger.begin_dispatch(self.provider_id, key) is not True:
                return failure()
        except Exception:
            return failure()

        response = payload = received_at = None
        error = None
        try:
            response = OfflineTransport.exchange(self._transport, request)
            received_at = utc_datetime(self._clock(), 'response receipt')
            payload = decode_response(response)
        except TransportFailure as caught:
            error = caught
        except Exception:
            error = TransportFailure(ErrorCode.TEMPORARY_FAILURE, True)
        # Any 2xx, including malformed/partial product evidence, consumes its cost.
        # No undocumented 4xx/5xx refund assumptions or automatic timeout retries.
        outcome, billing_error = self._billing_result(response)
        if billing_error is not None:
            error = billing_error
        try:
            settled = self._ledger.settle(self.provider_id, key, outcome)
            if (not _receipt_valid(settled, self.provider_id, key, outcome)
                    or settled.id != reserved.id or settled.window_id != reserved.window_id):
                return failure()
        except Exception:
            return failure()
        completed = self._clock()
        if error is not None:
            return unknown_result(request, started, completed, error.code, error.retryable)
        return self._mapper(payload, identity, context, started_at=started,
                            completed_at=completed, received_at=received_at)


class AmazonScraperAdapter(_OfflineAdapter):
    provider_id = 'amazon-scraper-api'
    _mapper = staticmethod(amazon_scraper_result)

    def __init__(self, *, documented_billing=False, **kwargs):
        if type(documented_billing) is not bool:
            raise ValueError('Explicit offline ASA billing policy required')
        super().__init__(**kwargs)
        self._documented_billing = documented_billing

    def _billing_result(self, response):
        if not self._documented_billing:
            return super()._billing_result(response)
        from .asa_contract import confirmed_standard_cost
        if confirmed_standard_cost(response):
            return State.CHARGED, None
        successful = type(response) is HTTPResponse and type(response.status) is int and 200 <= response.status <= 299
        return State.UNCERTAIN, TransportFailure() if successful else None


class ClairAdapter(_OfflineAdapter):
    provider_id = 'clair'
    _mapper = staticmethod(clair_result)
