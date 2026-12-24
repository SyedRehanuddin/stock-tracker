"""Clair contract and async bridge tests; every HTTP response is synthetic."""
import asyncio
from datetime import timedelta
from pathlib import Path

import pytest

from backend.app.providers import Availability
from backend.app.providers.amazon.transport import HTTPResponse, OfflineFailure, TransportFailure
from backend.app.quotas.domain import State
from backend.tests.test_amazon_adapters import QuotaDouble, IDENTITY, NOW
from backend.tests.test_amazon_secure_http import no_network, claim

FIXTURES = Path(__file__).parent / 'fixtures' / 'amazon'


def request():
    from backend.app.providers import AmazonTrackingScope, OfferContext, TrackingMode
    from backend.app.providers.amazon.transport import ProductRequest
    return ProductRequest('clair', IDENTITY, OfferContext(
        tracking=AmazonTrackingScope(TrackingMode.PIN_SPECIFIC, '700001')))


def fixture(state='available'):
    return HTTPResponse((FIXTURES / f'clair_{state}.json').read_bytes())


def test_published_contract_is_exact_but_executable_registry_stays_disabled():
    from backend.app.providers.amazon.http_policy import CLAIR_CONTRACT, provider_contract
    assert CLAIR_CONTRACT.endpoint == 'https://api.clair.im/v1/amazon/product'
    assert (CLAIR_CONTRACT.auth_header, CLAIR_CONTRACT.auth_prefix) == ('Authorization', 'Bearer ')
    for provider in ('clair', 'amazon-scraper-api'):
        with pytest.raises(TransportFailure): provider_contract(provider)


def test_offline_clair_runs_shared_secure_wire_with_fixed_fixture_auth(monkeypatch):
    import httpx2
    from backend.app.providers.amazon.clair_offline import OfflineClairHTTP
    captured = []
    original = httpx2.MockTransport.handle_async_request
    async def inspect(self, req):
        captured.append(req)
        return await original(self, req)
    monkeypatch.setattr(httpx2.MockTransport, 'handle_async_request', inspect)
    wire = OfflineClairHTTP([fixture()]); quota = QuotaDouble()
    raw = asyncio.run(wire._perform(request(), ledger=quota, claim=claim()))
    assert raw.received_at is not None and raw.body == fixture().body
    assert len(captured) == 1
    req = captured[0]
    assert req.method == 'GET' and req.url.host == 'api.clair.im'
    assert req.url.path == '/v1/amazon/product'
    assert dict(req.url.params) == {'asin':IDENTITY.product_id, 'country':'in', 'zip_code':'700001'}
    assert req.headers['Authorization'] == 'Bearer OFFLINE_CLAIR_FIXTURE'
    assert 'OFFLINE_CLAIR_FIXTURE' not in str(req.url)
    assert quota.calls == ['reserve', 'dispatch', ('settle', State.CHARGED)]


def test_thirty_five_second_response_decodes_and_maps_with_one_sixty_second_budget():
    from backend.app.providers.amazon.http_policy import HTTPBudget
    from backend.app.providers.amazon.mapping import clair_result
    from backend.app.providers.amazon.transport import decode_response
    budget = HTTPBudget()
    raw = HTTPResponse(fixture().body, elapsed_seconds=35)
    result = clair_result(decode_response(raw, limits=budget), IDENTITY, request().context,
        started_at=NOW, received_at=NOW+timedelta(seconds=35),
        completed_at=NOW+timedelta(seconds=37), limits=budget)
    assert result.availability == Availability.AVAILABLE
    assert result.observed_at == NOW+timedelta(seconds=35)
    legacy = clair_result(decode_response(raw, limits=budget), IDENTITY, request().context,
        started_at=NOW, completed_at=NOW+timedelta(seconds=35))
    assert legacy.availability == Availability.UNKNOWN and legacy.error.code == 'TIMEOUT'


@pytest.mark.parametrize('raw,state', [(fixture(), State.CHARGED),
    (HTTPResponse(b'{bad'), State.CHARGED), (HTTPResponse(b'{}', status=401), State.UNCERTAIN),
    (HTTPResponse(b'{}', status=403), State.UNCERTAIN), (HTTPResponse(b'{}', status=402), State.UNCERTAIN),
    (HTTPResponse(b'{}', status=429), State.UNCERTAIN), (HTTPResponse(b'{}', status=504), State.UNCERTAIN),
    (OfflineFailure.TIMEOUT, State.UNCERTAIN), (OfflineFailure.FAILURE, State.UNCERTAIN)])
def test_synthetic_http_outcomes_are_single_attempt_and_conservatively_settled(raw, state):
    from backend.app.providers.amazon.clair_offline import OfflineClairHTTP
    wire = OfflineClairHTTP([raw]); quota = QuotaDouble()
    async def run():
        try: await wire._perform(request(), ledger=quota, claim=claim())
        except TransportFailure: pass
    asyncio.run(run())
    assert quota.calls == ['reserve', 'dispatch', ('settle', state)]
    assert wire.remaining == 0


def test_offline_transport_public_entry_and_default_native_wire_stay_disabled():
    from backend.app.providers.amazon.clair_offline import OfflineClairHTTP
    from backend.app.providers.amazon.secure_http import SecureHTTPTransport
    class Source:
        def resolve(self, _): pytest.fail('Disabled native path read credentials')
    for wire in (OfflineClairHTTP([fixture()]), SecureHTTPTransport(Source())):
        with pytest.raises(TransportFailure): asyncio.run(wire.exchange(request()))
    with pytest.raises(TransportFailure):
        asyncio.run(SecureHTTPTransport(Source())._perform(request(), ledger=QuotaDouble(), claim=claim()))


def test_invalid_fixture_transport_cannot_be_injected():
    from backend.app.providers.amazon.clair_offline import OfflineClairHTTP
    from backend.app.real_checks.clair_offline import OfflineClairExecutor
    with pytest.raises(ValueError): OfflineClairHTTP([lambda: fixture()])
    with pytest.raises(ValueError): OfflineClairExecutor(None, object())


@pytest.mark.parametrize('url', ['https://api.clair.im/other', 'https://api.clair.im/v1/amazon/product/',
    'http://api.clair.im/v1/amazon/product', 'https://api.clair.im:443/v1/amazon/product',
    'https://api.clair.im.evil.invalid/v1/amazon/product',
    'https://api.clair.im/v1/amazon/product?api_key=OFFLINE',
    'https://user@api.clair.im/v1/amazon/product'])
def test_new_api_destination_allowlist_accepts_no_other_host_or_path(url):
    from backend.app.providers.amazon.transport import validate_destination
    with pytest.raises(TransportFailure): validate_destination('clair', url, approved_endpoint=url)


def test_published_url_shortcut_does_not_bypass_strict_string_validation():
    from backend.app.providers.amazon.transport import CLAIR_ENDPOINT, validate_destination
    class EqualToAnything:
        def __eq__(self, other): return True
    for candidate, approved in ((EqualToAnything(), CLAIR_ENDPOINT), (CLAIR_ENDPOINT, EqualToAnything())):
        with pytest.raises(TransportFailure): validate_destination('clair', candidate, approved_endpoint=approved)


def test_native_http_is_refused_even_if_a_contract_is_accidentally_registered(monkeypatch):
    import httpx2
    from backend.app.providers.amazon import http_policy as policy
    from backend.app.providers.amazon.secure_http import SecureHTTPTransport
    class Native(httpx2.AsyncBaseTransport):
        async def handle_async_request(self, _):
            pytest.fail('Native HTTP dispatch must be unconditionally disabled')
    monkeypatch.setattr(httpx2, 'AsyncHTTPTransport', lambda **kw: Native())
    monkeypatch.setattr(policy, '_CONTRACTS', {'clair': policy.CLAIR_CONTRACT})
    class Source:
        def resolve(self, _): return policy.ServerCredential('clair', 'OFFLINE_CLAIR_FIXTURE')
    quota = QuotaDouble()
    with pytest.raises(TransportFailure):
        asyncio.run(SecureHTTPTransport(Source())._perform(request(), ledger=quota, claim=claim()))
    assert quota.row.state == State.UNCERTAIN


def test_shared_wire_receipt_precedes_settlement_and_survives_thirty_five_seconds(monkeypatch):
    from backend.app.providers.amazon import secure_http, clair_offline
    from backend.app.providers.amazon.mapping import clair_result
    from backend.app.providers.amazon.transport import decode_response
    elapsed = [0]
    monkeypatch.setattr(secure_http, 'monotonic', lambda: elapsed[0])
    monkeypatch.setattr(secure_http, 'utc_now', lambda: NOW+timedelta(seconds=elapsed[0]))
    original = clair_offline._Bytes.__aiter__
    async def advance(self):
        elapsed[0] = 35
        async for chunk in original(self): yield chunk
    monkeypatch.setattr(clair_offline._Bytes, '__aiter__', advance)
    quota = QuotaDouble(); settle = quota.settle
    def slow_settlement(*args):
        elapsed[0] = 50
        return settle(*args)
    monkeypatch.setattr(quota, 'settle', slow_settlement)
    wire = clair_offline.OfflineClairHTTP([fixture()])
    capability = replace_claim_time(NOW+timedelta(seconds=90))
    raw = asyncio.run(wire._perform(request(), ledger=quota, claim=capability))
    assert raw.elapsed_seconds == 35 and raw.received_at == NOW+timedelta(seconds=35)
    result = clair_result(decode_response(raw, limits=wire._budget), IDENTITY, request().context,
        started_at=NOW, completed_at=NOW+timedelta(seconds=50), received_at=raw.received_at, limits=wire._budget)
    assert result.availability == Availability.AVAILABLE and result.observed_at == raw.received_at


def replace_claim_time(expires):
    from dataclasses import replace
    return replace(claim(), expires_at=expires)


def test_cancellation_at_http_await_keeps_uncertain_debit_and_propagates(monkeypatch):
    from backend.app.providers.amazon import clair_offline
    entered = None
    async def blocking(self):
        entered.set()
        await asyncio.Event().wait()
        yield b'never'
    monkeypatch.setattr(clair_offline._Bytes, '__aiter__', blocking)
    wire = clair_offline.OfflineClairHTTP([fixture()]); quota = QuotaDouble()
    async def run():
        nonlocal entered
        entered = asyncio.Event()
        task = asyncio.create_task(wire._perform(request(), ledger=quota, claim=claim()))
        await entered.wait(); task.cancel()
        with pytest.raises(asyncio.CancelledError): await task
    asyncio.run(run())
    assert quota.calls == ['reserve', 'dispatch', ('settle', State.UNCERTAIN)]


@pytest.mark.parametrize('raw', [HTTPResponse(b'x'*524289), HTTPResponse(b'<html/>', content_type='text/html'),
    HTTPResponse(b'{}', content_encoding='gzip'), HTTPResponse(b'{}', redirected=True)])
def test_invalid_synthetic_http_has_no_retry_or_refund(raw):
    from backend.app.providers.amazon.clair_offline import OfflineClairHTTP
    wire = OfflineClairHTTP([raw]); quota = QuotaDouble()
    with pytest.raises(TransportFailure):
        asyncio.run(wire._perform(request(), ledger=quota, claim=claim()))
    assert wire.remaining == 0 and quota.row.state == State.UNCERTAIN


@pytest.mark.parametrize('failure', ['reserve', 'dispatch', 'settle'])
def test_offline_wire_quota_failure_is_sanitized_and_never_retried(failure):
    from backend.app.providers.amazon.clair_offline import OfflineClairHTTP
    wire = OfflineClairHTTP([fixture()]); quota = QuotaDouble(failure=failure)
    with pytest.raises(TransportFailure) as caught:
        asyncio.run(wire._perform(request(), ledger=quota, claim=claim()))
    assert 'private' not in str(caught.value)
    assert wire.remaining == (0 if failure == 'settle' else 1)


def test_sixty_second_total_budget_includes_json_decoding(monkeypatch):
    from backend.app.providers.amazon import secure_http
    from backend.app.providers.amazon.clair_offline import OfflineClairHTTP
    clock = [0]
    monkeypatch.setattr(secure_http, 'monotonic', lambda: clock[0])
    original = secure_http.decode_response
    def slow_decode(*args, **kwargs):
        result = original(*args, **kwargs)
        clock[0] = 61
        return result
    monkeypatch.setattr(secure_http, 'decode_response', slow_decode)
    quota = QuotaDouble(); wire = OfflineClairHTTP([fixture()])
    with pytest.raises(TransportFailure) as caught:
        asyncio.run(wire._perform(request(), ledger=quota, claim=claim()))
    assert caught.value.code == 'TIMEOUT' and quota.row.state == State.CHARGED


def executor_clock(monkeypatch, *, state='available'):
    """Real offline wire/executor, virtual clocks and data-only SQL boundaries."""
    from types import SimpleNamespace
    from backend.app.providers.amazon import secure_http, clair_offline
    from backend.app.real_checks import clair_offline as execution
    clock = [0.0]
    results = []
    quota = QuotaDouble()
    jobs = SimpleNamespace(execution_request=lambda _: request(),
        record_execution_intent=lambda _: True, execution_authorized=lambda _: True,
        complete_execution=lambda _, result: results.append(result) or IDENTITY)
    monkeypatch.setattr(execution, 'RecurringChecks', lambda _: jobs)
    monkeypatch.setattr(execution, 'QuotaLedger', lambda _: quota)
    for module in (secure_http, execution):
        monkeypatch.setattr(module, 'monotonic', lambda: clock[0], raising=False)
        monkeypatch.setattr(module, 'utc_now', lambda: NOW+timedelta(seconds=clock[0]))
    original = clair_offline._Bytes.__aiter__
    async def receive(self):
        clock[0] = 35
        async for chunk in original(self): yield chunk
    monkeypatch.setattr(clair_offline._Bytes, '__aiter__', receive)
    wire = clair_offline.OfflineClairHTTP([fixture(state)])
    executor = execution.OfflineClairExecutor(None, wire)
    return SimpleNamespace(clock=clock, results=results, quota=quota, wire=wire,
        run=lambda: asyncio.run(executor.run(replace_claim_time(NOW+timedelta(seconds=90)))))


@pytest.mark.parametrize('phase', ['decode', 'map', 'settlement'])
@pytest.mark.parametrize('elapsed', [60, 61])
def test_executor_rejects_processing_at_shared_absolute_deadline(monkeypatch, phase, elapsed):
    from backend.app.real_checks import clair_offline as execution
    w = executor_clock(monkeypatch)
    mapped = []
    original_map = execution.clair_result
    def mapping(*args, **kwargs):
        mapped.append(True)
        result = original_map(*args, **kwargs)
        if phase == 'map': w.clock[0] = elapsed
        return result
    monkeypatch.setattr(execution, 'clair_result', mapping)
    if phase == 'decode':
        original = execution.decode_response
        def decode(*args, **kwargs):
            result = original(*args, **kwargs)
            w.clock[0] = elapsed
            return result
        monkeypatch.setattr(execution, 'decode_response', decode)
    elif phase == 'settlement':
        original = w.quota.settle
        def settle(*args, **kwargs):
            result = original(*args, **kwargs)
            w.clock[0] = elapsed
            return result
        monkeypatch.setattr(w.quota, 'settle', settle)
    assert w.run().status == 'PERSISTED'
    result = w.results[0]
    assert result.availability == Availability.UNKNOWN and result.error.code == 'TIMEOUT'
    assert result.price is None and result.metadata is None and result.observed_at is None
    assert result.check_completed_at == NOW+timedelta(seconds=elapsed)
    assert len(mapped) == (1 if phase == 'map' else 0)
    assert w.wire.remaining == 0
    assert w.quota.calls == ['reserve', 'dispatch', ('settle', State.CHARGED)]


@pytest.mark.parametrize('elapsed', [37, 59.999])
def test_executor_records_completion_after_mapping_preserving_receipt(monkeypatch, elapsed):
    from backend.app.real_checks import clair_offline as execution
    w = executor_clock(monkeypatch)
    original = execution.clair_result
    def mapping(*args, **kwargs):
        result = original(*args, **kwargs)
        w.clock[0] = elapsed
        return result
    monkeypatch.setattr(execution, 'clair_result', mapping)
    assert w.run().status == 'PERSISTED'
    result = w.results[0]
    assert result.availability == Availability.AVAILABLE
    assert result.check_started_at == NOW
    assert result.observed_at == NOW+timedelta(seconds=35)
    assert result.check_completed_at == NOW+timedelta(seconds=elapsed)
    assert w.quota.row.state == State.CHARGED and w.wire.remaining == 0
