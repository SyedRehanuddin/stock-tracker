"""HTTP mechanics use injected HTTPX responses; sockets and DNS are forbidden."""
import asyncio
from datetime import UTC, datetime, timedelta
from dataclasses import replace
import socket
from types import SimpleNamespace
from uuid import uuid4

import httpx2
import pytest

from backend.app.providers import AmazonTrackingScope, OfferContext, TrackingMode
from backend.app.providers.amazon.transport import ProductRequest, TransportFailure
from backend.app.real_checks.domain import Claim
from backend.app.quotas.domain import State
from backend.tests.test_amazon_adapters import IDENTITY, QuotaDouble


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    # Windows initializes its event-loop control socket before the provider guard.
    # All DNS/socket access while transport code executes is still forbidden.
    runner = asyncio.Runner()
    runner.get_loop()
    def denied(*args, **kwargs): pytest.fail('Transport test attempted network or DNS')
    monkeypatch.setattr(socket, 'getaddrinfo', denied)
    monkeypatch.setattr(socket.socket, 'connect', denied)
    monkeypatch.setattr(asyncio, 'run', runner.run)
    yield
    runner.close()


def claim(seconds=90):
    return Claim(uuid4(), uuid4(), uuid4(), 1, 'x'*43, datetime.now(UTC)+timedelta(seconds=seconds))


class Stream(httpx2.AsyncByteStream):
    def __init__(self, chunks, *, delay=0, advance=None):
        self.chunks, self.delay, self.advance = chunks, delay, advance
        self.closed = False

    async def __aiter__(self):
        for chunk in self.chunks:
            if self.delay: await asyncio.sleep(self.delay)
            if self.advance: self.advance[0] = 35
            if isinstance(chunk, Exception): raise chunk
            yield chunk

    async def aclose(self): self.closed = True


@pytest.fixture
def wire(monkeypatch):
    from backend.app.providers.amazon import http_policy as policy, secure_http as http
    contracts = {
        # These are fictional routes/header contracts, not vendor documentation.
        'amazon-scraper-api': policy._ProviderContract('amazon-scraper-api',
            'https://amazonscraperapi.com/offline-fixture', 'X-Fixture-Key', ''),
        'clair': policy._ProviderContract('clair', 'https://clair.im/offline-fixture', 'Authorization', 'Bearer '),
    }
    monkeypatch.setattr(policy, '_CONTRACTS', contracts)
    def build(*, provider='amazon-scraper-api', chunks=(b'{}',), status=200, headers=None,
              failure=None, delay=0, head_delay=0, advance=None, budget=None, ledger=None):
        requests, options = [], []
        stream = Stream(chunks, delay=delay, advance=advance)
        async def handler(request):
            requests.append(request)
            if head_delay: await asyncio.sleep(head_delay)
            if failure is not None: raise failure
            return httpx2.Response(status, headers=headers if headers is not None else {'Content-Type':'application/json'}, stream=stream)
        def factory(**kw):
            options.append(kw)
            return httpx2.MockTransport(handler)
        monkeypatch.setattr(httpx2, 'AsyncHTTPTransport', factory)
        class Source:
            def resolve(self, name): return policy.ServerCredential(name, 'OFFLINE_FIXTURE_TOKEN')
        transport = http.SecureHTTPTransport(Source(), budget=budget or policy.HTTPBudget())
        mode = AmazonTrackingScope(TrackingMode.GENERAL) if provider=='amazon-scraper-api' else AmazonTrackingScope(TrackingMode.PIN_SPECIFIC, '700001')
        request = ProductRequest(provider, IDENTITY, OfferContext(tracking=mode))
        quota = ledger or QuotaDouble()
        return SimpleNamespace(transport=transport, request=request, quota=quota,
            requests=requests, options=options, stream=stream,
            run=lambda c=None: asyncio.run(transport._perform(request, ledger=quota, claim=c or claim())))
    return build


def test_public_transport_cannot_read_credentials_or_construct_a_client():
    from backend.app.providers.amazon.secure_http import SecureHTTPTransport
    class PrivateSource:
        def resolve(self, provider): pytest.fail('Disabled transport read credentials')
    transport = SecureHTTPTransport(PrivateSource())
    with pytest.raises(TransportFailure, match='TEMPORARY_FAILURE'):
        asyncio.run(transport.exchange(None))


@pytest.mark.parametrize('provider', ['amazon-scraper-api', 'clair'])
def test_unverified_provider_contract_cannot_be_prepared(provider):
    from backend.app.providers.amazon.http_policy import provider_contract
    with pytest.raises(TransportFailure): provider_contract(provider)


def test_thirty_five_second_response_has_budget_but_thirty_second_lease_does_not():
    from backend.app.providers.amazon.http_policy import HTTPBudget, require_lease
    from backend.app.providers.amazon.transport import HTTPResponse, decode_response
    budget = HTTPBudget()
    assert decode_response(HTTPResponse(b'{}', elapsed_seconds=35), limits=budget) == {}
    now = datetime(2026, 10, 21, tzinfo=UTC)
    def claim(seconds):
        return Claim(uuid4(), uuid4(), uuid4(), 1, 'x'*43, now+timedelta(seconds=seconds))
    require_lease(claim(90), budget, now)
    with pytest.raises(TransportFailure): require_lease(claim(30), budget, now)


@pytest.mark.parametrize('provider', ['amazon-scraper-api', 'clair'])
def test_single_https_attempt_constructs_only_fixed_provider_parameters_and_server_headers(wire, provider):
    w = wire(provider=provider, chunks=(b'{"price":', b'4013}'))
    result = w.run()
    assert result.body == b'{"price":4013}' and w.stream.closed
    assert len(w.requests) == 1
    request = w.requests[0]
    assert request.method == 'GET' and request.url.path == '/offline-fixture'
    assert request.url.host == ('clair.im' if provider=='clair' else 'amazonscraperapi.com')
    assert dict(request.url.params) == ({'asin':'B0GQTSHLLR','country':'in','zip_code':'700001'} if provider=='clair' else {'query':'B0GQTSHLLR','domain':'in'})
    assert request.headers['Accept-Encoding'] == 'identity'
    assert request.headers['Authorization' if provider=='clair' else 'X-Fixture-Key'] == ('Bearer ' if provider=='clair' else '')+'OFFLINE_FIXTURE_TOKEN'
    assert 'OFFLINE_FIXTURE_TOKEN' not in str(request.url)
    assert w.options[0]['verify'] is True and w.options[0]['trust_env'] is False
    assert w.options[0]['proxy'] is None and w.options[0]['retries'] == 0
    assert request.extensions['timeout'] == {'connect':5, 'read':45, 'write':5, 'pool':1}
    assert w.quota.calls == ['reserve','dispatch',('settle',State.CHARGED)]


def test_thirty_five_second_clair_stream_is_not_rejected_by_legacy_twenty_second_limit(wire, monkeypatch):
    from backend.app.providers.amazon import secure_http
    clock = [0]
    monkeypatch.setattr(secure_http, 'monotonic', lambda: clock[0])
    w = wire(provider='clair', advance=clock)
    assert w.run().elapsed_seconds == 35
    assert w.quota.row.state == State.CHARGED


@pytest.mark.parametrize('status,code', [(504,'TIMEOUT'),(401,'TEMPORARY_FAILURE'),(403,'TEMPORARY_FAILURE'),
    (402,'TEMPORARY_FAILURE'),(429,'TEMPORARY_FAILURE'),(302,'INVALID_DATA'),(500,'TEMPORARY_FAILURE')])
def test_http_errors_never_retry_follow_redirect_or_refund(wire, status, code):
    w = wire(status=status, headers={'Location':'https://evil.invalid/', 'Content-Type':'application/json'})
    with pytest.raises(TransportFailure) as error: w.run()
    assert error.value.code == code and w.stream.closed and len(w.requests)==1
    assert w.quota.calls == ['reserve','dispatch',('settle',State.UNCERTAIN)]


@pytest.mark.parametrize('headers,chunks', [
    ({'Content-Type':'text/html'},(b'<html>blocked</html>',)),
    ({'Content-Type':'application/json','Content-Encoding':'gzip'},(b'compressed',)),
    ({'Content-Type':'application/json','Content-Length':'9999999'},(b'{}',)),
    ({'Content-Type':'application/json','Content-Length':'-1'},(b'{}',)),
    ({'Content-Type':'application/json','Content-Length':'2','Transfer-Encoding':'chunked'},(b'{}',)),
    ([('Content-Type','application/json'),('Content-Type','text/html')],(b'{}',)),
    ([('Content-Type','application/json'),('Content-Length','2'),('Content-Length','2')],(b'{}',)),
    ({'Content-Type':'application/json'},(b'x'*400000,b'x'*200000)),
])
def test_incomplete_or_forbidden_responses_are_bounded_and_billing_remains_uncertain(wire, headers, chunks):
    w = wire(headers=headers, chunks=chunks)
    with pytest.raises(TransportFailure): w.run()
    assert w.stream.closed and w.quota.row.state == State.UNCERTAIN
    assert len(w.requests)==1


@pytest.mark.parametrize('body', [b'{broken',b'[]',b'{"x":NaN}',b'{"asin":"A","asin":"B"}',b'\xff'])
def test_complete_malformed_json_is_charged_without_product_evidence(wire, body):
    w = wire(chunks=(body,))
    with pytest.raises(TransportFailure) as error: w.run()
    assert error.value.code == 'INVALID_DATA' and w.quota.row.state == State.CHARGED
    assert w.stream.closed and len(w.requests)==1


@pytest.mark.parametrize('error,code', [(httpx2.ConnectError('OFFLINE_PRIVATE_DETAIL'),'TEMPORARY_FAILURE'),
    (httpx2.ReadTimeout('OFFLINE_PRIVATE_DETAIL'),'TIMEOUT')])
def test_connection_errors_are_sanitized_uncertain_and_never_retried(wire, error, code):
    w = wire(failure=error)
    with pytest.raises(TransportFailure) as caught: w.run()
    assert caught.value.code==code and 'OFFLINE_PRIVATE_DETAIL' not in str(caught.value)
    assert len(w.requests)==1 and w.quota.row.state == State.UNCERTAIN


def test_absolute_deadline_cancels_stream_and_retains_uncertain_debit(wire):
    from backend.app.providers.amazon.http_policy import HTTPBudget
    w = wire(delay=.1,budget=HTTPBudget(connect_seconds=.05,read_seconds=.05,total_seconds=.05))
    with pytest.raises(TransportFailure) as caught: w.run()
    assert caught.value.code=='TIMEOUT' and w.stream.closed
    assert w.quota.row.state == State.UNCERTAIN


@pytest.mark.parametrize('permit', [False,None,1,'true'])
def test_no_request_without_exact_committed_quota_permission(wire, permit):
    w = wire(ledger=QuotaDouble(permit=permit))
    with pytest.raises(TransportFailure): w.run()
    assert w.requests==[] and not w.options and w.quota.calls==['reserve','dispatch']


def test_lease_budget_failure_precedes_credentials_quota_and_http(wire):
    w = wire()
    with pytest.raises(TransportFailure): w.run(claim(30))
    assert w.quota.calls==[] and w.requests==[] and not w.options


@pytest.mark.parametrize('changes', [{'total_seconds':91},{'connect_seconds':11},{'read_seconds':61},
    {'total_seconds':float('nan')},{'connect_seconds':True},{'read_seconds':None},
    {'total_seconds':0},{'verify_tls':False},{'follow_redirects':True},
    {'trust_environment':True},{'max_attempts':2},{'max_response_bytes':524289}])
def test_budget_cannot_disable_security_or_expand_absolute_bounds(changes):
    from backend.app.providers.amazon.http_policy import HTTPBudget
    with pytest.raises(ValueError): HTTPBudget(**changes)


def test_existing_adapters_and_recurring_executor_reject_the_new_transport(wire):
    from backend.app.providers.amazon.adapters import AmazonScraperAdapter,ClairAdapter
    from backend.app.real_checks.execution import OfflineCheckExecutor
    w = wire()
    for cls in (AmazonScraperAdapter,ClairAdapter):
        with pytest.raises(ValueError): cls(transport=w.transport,ledger=w.quota)
    with pytest.raises(ValueError): OfflineCheckExecutor(None,w.transport)
    assert not w.options and w.quota.calls==[]


def test_default_private_path_fails_before_secret_quota_or_client(monkeypatch):
    from backend.app.providers.amazon.secure_http import SecureHTTPTransport
    class Source:
        def resolve(self, provider): pytest.fail('Unconfigured provider accessed a secret')
    def client(*args): pytest.fail('Unconfigured provider created an HTTP client')
    monkeypatch.setattr(SecureHTTPTransport, '_client', client)
    quota = QuotaDouble()
    for provider, scope in [('amazon-scraper-api',AmazonTrackingScope(TrackingMode.GENERAL)),
                            ('clair',AmazonTrackingScope(TrackingMode.PIN_SPECIFIC,'700001'))]:
        request=ProductRequest(provider,IDENTITY,OfferContext(tracking=scope))
        with pytest.raises(TransportFailure):
            asyncio.run(SecureHTTPTransport(Source())._perform(request,ledger=quota,claim=claim()))
    assert quota.calls==[]


@pytest.mark.parametrize('stage', ['reserve','dispatch','settle'])
def test_quota_failures_never_leak_details_or_return_unsettled_evidence(wire, stage):
    w=wire(ledger=QuotaDouble(failure=stage))
    with pytest.raises(TransportFailure) as caught: w.run()
    assert 'private' not in str(caught.value)
    assert len(w.requests)==(1 if stage=='settle' else 0)
    if stage=='settle': assert w.quota.row.state==State.UNCERTAIN


@pytest.mark.parametrize('change', [{'provider_id':'clair'},{'units':1},{'request_id':uuid4()},
    {'state':State.CHARGED},{'state':State.UNCERTAIN}])
def test_wrong_or_terminal_debit_cannot_authorize_a_request(wire, change):
    w=wire(ledger=QuotaDouble(bad_receipt=change))
    with pytest.raises(TransportFailure):w.run()
    assert w.quota.calls==['reserve'] and w.requests==[] and not w.options


def test_settlement_identity_must_match_the_reserved_receipt(wire,monkeypatch):
    w=wire()
    original=w.quota.settle
    def settle(*args,**kw):return replace(original(*args,**kw),id=uuid4())
    monkeypatch.setattr(w.quota,'settle',settle)
    with pytest.raises(TransportFailure):w.run()
    assert len(w.requests)==1 and w.stream.closed


def test_lease_budget_is_rechecked_after_committed_permission(wire,monkeypatch):
    from backend.app.providers.amazon import secure_http
    w=wire(); now=datetime.now(UTC); original=w.quota.begin_dispatch
    monkeypatch.setattr(secure_http,'utc_now',lambda:now)
    def dispatch(*args):
        result=original(*args)
        monkeypatch.setattr(secure_http,'utc_now',lambda:now+timedelta(seconds=31))
        return result
    monkeypatch.setattr(w.quota,'begin_dispatch',dispatch)
    with pytest.raises(TransportFailure):w.run()
    assert not w.options and not w.requests
    assert w.quota.calls==['reserve','dispatch',('settle',State.UNCERTAIN)]


def test_total_deadline_also_covers_waiting_for_headers(wire):
    from backend.app.providers.amazon.http_policy import HTTPBudget
    w=wire(head_delay=.1,budget=HTTPBudget(connect_seconds=.05,read_seconds=.05,total_seconds=.05))
    with pytest.raises(TransportFailure) as caught:w.run()
    assert caught.value.code=='TIMEOUT' and len(w.requests)==1
    assert w.quota.row.state==State.UNCERTAIN


def test_cancelled_attempt_closes_stream_and_conservatively_settles_once(wire):
    w=wire(delay=.1)
    async def cancel():
        task=asyncio.create_task(w.transport._perform(w.request,ledger=w.quota,claim=claim()))
        await asyncio.sleep(.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):await task
    asyncio.run(cancel())
    assert w.stream.closed and w.quota.calls==['reserve','dispatch',('settle',State.UNCERTAIN)]


@pytest.mark.parametrize('value', ['', 'OFFLINE\nVALUE', 'OFFLINE\rVALUE', 'a'*513, 'clé'])
def test_credential_validation_and_repr_never_echo_secret_values(value):
    from backend.app.providers.amazon.http_policy import ServerCredential
    with pytest.raises(ValueError) as caught:ServerCredential('clair',value)
    assert value=='' or value not in str(caught.value)
    assert 'OFFLINE_FIXTURE_TOKEN' not in repr(ServerCredential('clair','OFFLINE_FIXTURE_TOKEN'))


def test_cross_provider_credential_is_rejected_before_reservation(wire,monkeypatch):
    from backend.app.providers.amazon.http_policy import ServerCredential
    w=wire()
    monkeypatch.setattr(w.transport._credentials,'resolve',lambda _:ServerCredential('clair','OFFLINE_FIXTURE_TOKEN'))
    with pytest.raises(TransportFailure):w.run()
    assert not w.requests and not w.quota.calls


@pytest.mark.parametrize('url', ['http://clair.im/offline-fixture','https://127.0.0.1/fixture',
    'https://clair.im.evil.invalid/fixture','https://user@clair.im/fixture',
    'https://clair.im/fixture?key=OFFLINE','https://clair.im:443/fixture'])
def test_contract_cannot_accept_arbitrary_or_unsafe_destinations(url):
    from backend.app.providers.amazon.http_policy import _ProviderContract
    with pytest.raises(TransportFailure):_ProviderContract('clair',url,'Authorization','Bearer ')


def test_health_catalog_and_unknown_live_route_cannot_construct_provider_http(monkeypatch):
    from backend.app.main import create_app
    from backend.app.providers.amazon.secure_http import SecureHTTPTransport
    def denied(*args,**kw):pytest.fail('Application activated provider HTTP')
    monkeypatch.setattr(SecureHTTPTransport,'_client',denied)
    async def visit():
        async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=create_app()),base_url='http://offline.test') as client:
            health=await client.get('/health')
            catalog=await client.get('/api/mock-catalog')
            live=await client.post('/api/real-checks',json={'provider':'clair'})
        assert health.status_code==200 and len(catalog.json())==3 and live.status_code==404
        assert all(product['simulated'] is True for product in catalog.json())
    asyncio.run(visit())


def test_expired_total_budget_during_client_setup_cannot_start_a_request(wire,monkeypatch):
    from backend.app.providers.amazon import secure_http
    w=wire(); clock=[0]; original=httpx2.AsyncHTTPTransport
    monkeypatch.setattr(secure_http,'monotonic',lambda:clock[0])
    def delayed_setup(**kwargs):
        transport=original(**kwargs)
        clock[0]=61
        return transport
    monkeypatch.setattr(httpx2,'AsyncHTTPTransport',delayed_setup)
    with pytest.raises(TransportFailure) as caught:w.run()
    assert caught.value.code=='TIMEOUT' and w.requests==[]
    assert w.quota.row.state==State.UNCERTAIN


def test_executor_deadline_is_not_renewed_when_wire_starts_after_quota_work(wire, monkeypatch):
    from backend.app.providers.amazon import secure_http
    clock = [1000.0]
    monkeypatch.setattr(secure_http, 'monotonic', lambda: clock[0])
    w = wire(provider='clair')
    original_dispatch = w.quota.begin_dispatch
    def dispatch(*args):
        result = original_dispatch(*args)
        clock[0] += 30
        return result
    monkeypatch.setattr(w.quota, 'begin_dispatch', dispatch)
    original_stream = Stream.__aiter__
    async def receive(self):
        clock[0] += 35
        async for chunk in original_stream(self): yield chunk
    monkeypatch.setattr(Stream, '__aiter__', receive)
    with pytest.raises(TransportFailure) as caught:
        asyncio.run(w.transport._perform(w.request, ledger=w.quota, claim=claim(), deadline=1060))
    assert caught.value.code == 'TIMEOUT' and w.stream.closed
    assert len(w.requests) == 1 and w.quota.row.state == State.UNCERTAIN
    assert w.quota.calls == ['reserve', 'dispatch', ('settle', State.UNCERTAIN)]
