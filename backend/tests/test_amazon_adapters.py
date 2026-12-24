"""Real adapter orchestration with offline replay and an in-memory quota double.

Quota SQL/concurrency stays covered by the existing PostgreSQL R3A suite. This
double supplies the external ledger boundary without provisioning any quota here.
"""
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
import socket
from uuid import uuid4

import pytest

from backend.app.providers import AmazonTrackingScope, Availability, OfferContext, ProductIdentity, StockProvider, TrackingMode
from backend.app.quotas.domain import Receipt, State

FIXTURES = Path(__file__).parent / 'fixtures' / 'amazon'
NOW = datetime(2026, 10, 21, 12, tzinfo=UTC)
IDENTITY = ProductIdentity('amazon-in', 'B0GQTSHLLR')


@pytest.fixture(autouse=True)
def forbid_provider_network(monkeypatch):
    def denied(*args, **kwargs):
        pytest.fail('Offline adapter attempted network access')
    monkeypatch.setattr(socket, 'getaddrinfo', denied)
    monkeypatch.setattr(socket.socket, 'connect', denied)


class QuotaDouble:
    def __init__(self, *, failure=None, bad_receipt=None, permit=True):
        self.calls = []
        self.failure, self.bad_receipt, self.permit = failure, bad_receipt, permit
        self.row = None

    def reserve(self, provider, key):
        self.calls.append('reserve')
        if self.failure == 'reserve':
            raise RuntimeError('private database detail')
        self.row = Receipt(uuid4(), uuid4(), key, provider, 5 if provider == 'amazon-scraper-api' else 1, State.RESERVED)
        if self.bad_receipt:
            self.row = replace(self.row, **self.bad_receipt)
        return self.row

    def begin_dispatch(self, provider, key):
        self.calls.append('dispatch')
        if self.failure == 'dispatch':
            raise RuntimeError('private uncertain commit detail')
        self.row = replace(self.row, state=State.UNCERTAIN)
        return self.permit

    def settle(self, provider, key, outcome, *, not_sent=False):
        self.calls.append(('settle', outcome))
        assert not_sent is False  # Dispatched requests are never automatically refunded.
        if self.failure == 'settle':
            raise RuntimeError('private settlement detail')
        self.row = replace(self.row, state=outcome)
        return self.row


def setup(provider='amazon-scraper-api', *, raw=None, ledger=None):
    from backend.app.providers.amazon.adapters import AmazonScraperAdapter, ClairAdapter
    from backend.app.providers.amazon.transport import HTTPResponse, OfflineTransport
    cls = AmazonScraperAdapter if provider == 'amazon-scraper-api' else ClairAdapter
    prefix = 'asa' if provider == 'amazon-scraper-api' else 'clair'
    response = raw if raw is not None else HTTPResponse((FIXTURES / f'{prefix}_available.json').read_bytes())
    transport = OfflineTransport([response])
    quota = ledger or QuotaDouble()
    adapter = cls(transport=transport, ledger=quota,
                  clock=iter([NOW, NOW + timedelta(seconds=1), NOW + timedelta(seconds=2)]).__next__)
    scope = AmazonTrackingScope(TrackingMode.GENERAL) if prefix == 'asa' else AmazonTrackingScope(TrackingMode.PIN_SPECIFIC, '700001')
    return adapter, quota, transport, OfferContext(tracking=scope)


@pytest.mark.parametrize('provider', ['amazon-scraper-api', 'clair'])
def test_check_uses_existing_provider_contract_and_committed_quota_protocol(provider):
    adapter, quota, transport, context = setup(provider)
    assert isinstance(adapter, StockProvider)
    result = adapter.check(IDENTITY, context)
    assert result.availability == Availability.AVAILABLE and result.successful
    assert quota.calls == ['reserve', 'dispatch', ('settle', State.CHARGED)]
    assert quota.row.units == (5 if provider == 'amazon-scraper-api' else 1)
    assert quota.row.state == State.CHARGED


@pytest.mark.parametrize('failure', ['reserve', 'dispatch'])
def test_failed_quota_commit_never_consumes_transport_or_exposes_details(failure):
    adapter, quota, transport, context = setup(ledger=QuotaDouble(failure=failure))
    result = adapter.check(IDENTITY, context)
    assert result.availability == Availability.UNKNOWN and result.price is None
    assert 'private' not in result.error.message
    assert transport.exchange(None).status == 200  # No send occurred.
    assert not any(isinstance(call, tuple) for call in quota.calls)


@pytest.mark.parametrize('bad_receipt', [
    {'provider_id': 'clair'}, {'units': 1}, {'request_id': uuid4()},
    {'state': State.RELEASED}, {'state': State.UNCERTAIN}, {'replayed': True},
])
def test_wrong_or_replayed_reservation_cannot_authorize_transport(bad_receipt):
    adapter, quota, transport, context = setup(ledger=QuotaDouble(bad_receipt=bad_receipt))
    result = adapter.check(IDENTITY, context)
    assert result.availability == Availability.UNKNOWN
    assert quota.calls == ['reserve'] and transport.exchange(None).status == 200


@pytest.mark.parametrize('permit', [False, None, 1, 'true'])
def test_only_one_explicit_true_dispatch_permit_can_send(permit):
    adapter, quota, transport, context = setup(ledger=QuotaDouble(permit=permit))
    assert adapter.check(IDENTITY, context).availability == Availability.UNKNOWN
    assert quota.calls == ['reserve', 'dispatch']
    assert transport.exchange(None).status == 200


def test_settlement_failure_suppresses_observation_and_preserves_uncertain_debit():
    adapter, quota, transport, context = setup(ledger=QuotaDouble(failure='settle'))
    result = adapter.check(IDENTITY, context)
    assert result.availability == Availability.UNKNOWN and result.price is None
    assert quota.row.state == State.UNCERTAIN


@pytest.mark.parametrize('provider', ['amazon-scraper-api', 'clair'])
@pytest.mark.parametrize('status,code', [(504, 'TIMEOUT'), (429, 'TEMPORARY_FAILURE'),
    (401, 'TEMPORARY_FAILURE'), (402, 'TEMPORARY_FAILURE'), (403, 'TEMPORARY_FAILURE'),
    (404, 'PRODUCT_NOT_FOUND'), (500, 'TEMPORARY_FAILURE'), (302, 'INVALID_DATA')])
def test_http_failure_is_unknown_and_billing_remains_consumed(provider, status, code):
    from backend.app.providers.amazon.transport import HTTPResponse
    adapter, quota, transport, context = setup(provider, raw=HTTPResponse(b'private upstream detail', status=status))
    result = adapter.check(IDENTITY, context)
    assert result.availability == Availability.UNKNOWN and result.error.code == code
    assert result.price is None and quota.row.state == State.UNCERTAIN
    assert quota.calls == ['reserve', 'dispatch', ('settle', State.UNCERTAIN)]
    assert 'private' not in result.error.message


@pytest.mark.parametrize('failure', ['TIMEOUT', 'FAILURE'])
def test_timeout_or_unknown_transport_failure_is_not_retried_or_refunded(failure):
    from backend.app.providers.amazon.transport import OfflineFailure
    adapter, quota, transport, context = setup(raw=OfflineFailure(failure))
    result = adapter.check(IDENTITY, context)
    assert result.availability == Availability.UNKNOWN and quota.row.state == State.UNCERTAIN
    assert quota.calls == ['reserve', 'dispatch', ('settle', State.UNCERTAIN)]


@pytest.mark.parametrize('body', [b'{broken', b'{"error":"private error"}',
    b'{"asin":"B0DRD8D59Z"}', b'null'])
def test_two_hundred_invalid_product_is_charged_but_never_available(body):
    from backend.app.providers.amazon.transport import HTTPResponse
    adapter, quota, transport, context = setup(raw=HTTPResponse(body))
    result = adapter.check(IDENTITY, context)
    assert result.availability == Availability.UNKNOWN and quota.row.state == State.CHARGED


@pytest.mark.parametrize('provider', ['amazon-scraper-api', 'clair'])
def test_valid_unavailable_is_a_successful_billable_result_not_fallback(provider):
    from backend.app.providers.amazon.transport import HTTPResponse
    prefix = 'asa' if provider == 'amazon-scraper-api' else 'clair'
    raw = HTTPResponse((FIXTURES / f'{prefix}_unavailable.json').read_bytes())
    adapter, quota, transport, context = setup(provider, raw=raw)
    result = adapter.check(ProductIdentity('amazon-in', 'B0DRD8D59Z'), context)
    assert result.availability == Availability.UNAVAILABLE and result.successful
    assert result.price is None and quota.row.state == State.CHARGED


def test_default_and_missing_ledger_paths_are_disabled_without_quota_or_environment_access(monkeypatch):
    from backend.app.providers.amazon.adapters import AmazonScraperAdapter, ClairAdapter
    def private_read(*args, **kwargs):
        pytest.fail('Disabled adapters accessed private configuration')
    monkeypatch.setattr(Path, 'open', private_read)
    for cls, context in [(AmazonScraperAdapter, OfferContext(tracking=AmazonTrackingScope(TrackingMode.GENERAL))),
                         (ClairAdapter, OfferContext(tracking=AmazonTrackingScope(TrackingMode.PIN_SPECIFIC, '700001')))]:
        result = cls().check(IDENTITY, context)
        assert result.availability == Availability.UNKNOWN and result.error.retryable is False


def test_arbitrary_live_transport_or_subclass_is_unreachable_even_with_injected_quota():
    from backend.app.providers.amazon.adapters import AmazonScraperAdapter
    from backend.app.providers.amazon.transport import HTTPResponse, OfflineTransport
    class LiveClient:
        def exchange(self, request):
            pytest.fail('Live transport was accepted')
    class Subclass(OfflineTransport):
        def exchange(self, request):
            pytest.fail('Override was accepted')
    for value in [LiveClient(), Subclass([HTTPResponse(b'{}')])]:
        with pytest.raises(ValueError):
            AmazonScraperAdapter(transport=value, ledger=QuotaDouble())
    with pytest.raises(TypeError):
        AmazonScraperAdapter(allow_network=True)


@pytest.mark.parametrize('provider', ['amazon-scraper-api', 'clair'])
def test_wrong_delivery_mode_never_reserves_or_dispatches(provider):
    adapter, quota, transport, context = setup(provider)
    wrong = (OfferContext(tracking=AmazonTrackingScope(TrackingMode.PIN_SPECIFIC, '700001'))
             if provider == 'amazon-scraper-api' else OfferContext(tracking=AmazonTrackingScope(TrackingMode.GENERAL)))
    result = adapter.check(IDENTITY, wrong)
    assert result.availability == Availability.UNKNOWN and quota.calls == []
    assert transport.exchange(None).status == 200


@pytest.mark.parametrize('identity,context', [
    ('B0GQTSHLLR', OfferContext()),
    (ProductIdentity('amazon-in', 'bad'), OfferContext(tracking=AmazonTrackingScope(TrackingMode.GENERAL))),
    (IDENTITY, OfferContext()),
    (IDENTITY, OfferContext(seller_id='selector', tracking=AmazonTrackingScope(TrackingMode.GENERAL))),
])
def test_unsafe_or_unsupported_request_inputs_never_reach_quota(identity, context):
    adapter, quota, transport, valid = setup()
    with pytest.raises(ValueError):
        adapter.check(identity, context)
    assert quota.calls == [] and transport.exchange(None).status == 200


@pytest.mark.parametrize('settlement_delay', [2, 30])
def test_receipt_is_captured_before_settlement_and_not_relabelled_as_fresh(settlement_delay, monkeypatch):
    from backend.app.providers.amazon.transport import OfflineTransport
    adapter, quota, transport, context = setup()
    current = [NOW]
    adapter._clock = lambda: current[0]
    exchange, settle = OfflineTransport.exchange, quota.settle
    def received(self, request):
        result = exchange(self, request)
        current[0] = NOW + timedelta(seconds=1)
        return result
    def delayed_settlement(*args, **kwargs):
        result = settle(*args, **kwargs)
        current[0] = NOW + timedelta(seconds=settlement_delay)
        return result
    monkeypatch.setattr(OfflineTransport, 'exchange', received)
    monkeypatch.setattr(quota, 'settle', delayed_settlement)
    result = adapter.check(IDENTITY, context)
    assert result.availability == Availability.AVAILABLE
    assert result.observed_at == NOW + timedelta(seconds=1)
    assert result.check_completed_at == NOW + timedelta(seconds=settlement_delay)


def test_replaced_transport_cannot_open_a_live_execution_path():
    adapter, quota, transport, context = setup()
    class LiveClient:
        def exchange(self, request):
            pytest.fail('A replaced live transport executed')
    adapter._transport = LiveClient()
    assert adapter.check(IDENTITY, context).availability == Availability.UNKNOWN
    assert quota.calls == []


def test_invalid_local_start_clock_is_rejected_before_quota_or_dispatch():
    adapter, quota, transport, context = setup()
    adapter._clock = lambda: NOW.replace(tzinfo=None)
    with pytest.raises(ValueError):
        adapter.check(IDENTITY, context)
    assert quota.calls == [] and transport.exchange(None).status == 200
