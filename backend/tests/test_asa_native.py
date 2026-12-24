"""ASA's explicitly approved URL-key exception; synthetic HTTP only."""
import asyncio
from dataclasses import replace
import logging
import traceback

import httpx2
import pytest

from backend.tests.test_amazon_secure_http import no_network, claim
from backend.tests.test_amazon_adapters import IDENTITY, QuotaDouble
from backend.app.providers import AmazonTrackingScope, OfferContext, TrackingMode
from backend.app.providers.amazon.transport import HTTPResponse, ProductRequest, TransportFailure


def request():
    return ProductRequest('amazon-scraper-api', IDENTITY,
        OfferContext(tracking=AmazonTrackingScope(TrackingMode.GENERAL)))


def test_asa_exception_has_one_fixed_endpoint_and_no_default_activation():
    from backend.app.providers.amazon.asa_native import ASA_ENDPOINT, validate_asa_endpoint
    from backend.app.providers.amazon.http_policy import provider_contract
    assert ASA_ENDPOINT == 'https://api.amazonscraperapi.com/api/v1/amazon/product'
    validate_asa_endpoint(ASA_ENDPOINT)
    for url in [ASA_ENDPOINT+'?api_key=bad', ASA_ENDPOINT+'/',
                'https://api.amazonscraperapi.com/v1/amazon/product',
                'http://api.amazonscraperapi.com/api/v1/amazon/product',
                'https://api.amazonscraperapi.com.evil.invalid/api/v1/amazon/product']:
        with pytest.raises(TransportFailure): validate_asa_endpoint(url)
    with pytest.raises(TransportFailure): provider_contract('amazon-scraper-api')


def test_wire_uses_url_key_only_in_the_approved_synthetic_request(caplog, monkeypatch):
    from backend.app.providers.amazon.asa_native import OfflineASAHTTP, ASA_ENDPOINT
    key='SYNTHETIC_ASA_QUERY_SECRET'
    wire=OfflineASAHTTP([HTTPResponse(b'{}',headers=(('Asa-Cost','5'),))],key=key)
    prepared=wire._prepare(request())
    assert key not in repr(prepared) and key not in repr(wire)
    seen=[];original=wire._reply
    async def reply(req):
        seen.append((req.url.host,req.url.path,dict(req.url.params)))
        logging.getLogger('httpx2').warning('URL %s',req.url)
        return await original(req)
    monkeypatch.setattr(wire,'_reply',reply)
    with caplog.at_level(logging.DEBUG):
        raw=asyncio.run(wire._perform(request(),ledger=QuotaDouble(),claim=claim()))
    assert raw.status==200 and wire.remaining==0
    assert seen==[('api.amazonscraperapi.com','/api/v1/amazon/product',
        {'query':IDENTITY.product_id,'domain':'in','api_key':key})]
    assert key not in caplog.text and key not in repr(raw)


def test_native_public_exchange_never_resolves_a_secret_or_sends():
    from backend.app.providers.amazon.asa_native import ASAProviderHTTP
    wire=ASAProviderHTTP(None)
    with pytest.raises(TransportFailure): asyncio.run(wire.exchange(request()))


def test_native_private_entry_refuses_unbound_execution_before_key_access():
    from backend.app.providers.amazon.asa_native import ASAProviderHTTP
    class ForbiddenSource:
        def resolve(self,provider):pytest.fail('Unbound execution accessed credentials')
    wire=ASAProviderHTTP(ForbiddenSource());q=QuotaDouble()
    with pytest.raises(TransportFailure):asyncio.run(wire._perform(request(),ledger=q,claim=claim()))
    assert not q.calls and not wire.native_attempted


def test_timeout_exception_cannot_disclose_a_url_key(monkeypatch, caplog):
    from backend.app.providers.amazon.asa_native import OfflineASAHTTP
    key='SYNTHETIC_ASA_QUERY_SECRET'
    wire=OfflineASAHTTP([HTTPResponse(b'{}')],key=key)
    async def fail(req):
        logging.getLogger('httpcore.http11').error('trace %s', req.url,exc_info=True)
        raise httpx2.ReadTimeout(str(req.url),request=req)
    monkeypatch.setattr(wire,'_reply',fail)
    q=QuotaDouble()
    with caplog.at_level(logging.DEBUG),pytest.raises(TransportFailure) as error:
        asyncio.run(wire._perform(request(),ledger=q,claim=claim()))
    assert key not in ''.join(traceback.format_exception(error.value))
    assert key not in caplog.text and q.row.state=='UNCERTAIN'


@pytest.mark.parametrize('raw',[
    HTTPResponse(b'{}',redirected=True),HTTPResponse(b'{}',status=401),HTTPResponse(b'{}',status=402),
    HTTPResponse(b'{}',status=403),HTTPResponse(b'{}',status=429),HTTPResponse(b'{}',status=504),
    HTTPResponse(b'{}'),HTTPResponse(b'{}',headers=(('Asa-Cost','0'),)),
    HTTPResponse(b'{}',headers=(('Asa-Cost','15'),)),
    HTTPResponse(b'{}',headers=(('Asa-Cost','5'),('asa-cost','5'))),
    HTTPResponse(b'{}',headers=(('Asa-Cost','5'),('Asa-Source-Status','403'))),
    HTTPResponse(b'{}',headers=(('Asa-Cost','5'),('Asa-Resolved-Url','https://amazon.in/dp/B0DRD8D59Z'))),
    HTTPResponse(b'{}',content_type='text/html',headers=(('Asa-Cost','5'),)),
    HTTPResponse(b'x'*(512*1024+1),headers=(('Asa-Cost','5'),)),
])
def test_redirect_error_invalid_cost_and_source_proofs_retain_uncertainty(raw):
    from backend.app.providers.amazon.asa_native import OfflineASAHTTP
    wire=OfflineASAHTTP([raw]);q=QuotaDouble()
    with pytest.raises(TransportFailure):asyncio.run(wire._perform(request(),ledger=q,claim=claim()))
    assert q.row.state=='UNCERTAIN' and wire.remaining==0


def test_malformed_billable_json_is_charged_but_never_successfully_decoded():
    from backend.app.providers.amazon.asa_native import OfflineASAHTTP
    q=QuotaDouble();wire=OfflineASAHTTP([HTTPResponse(b'{bad',headers=(('Asa-Cost','5'),))])
    with pytest.raises(TransportFailure):asyncio.run(wire._perform(request(),ledger=q,claim=claim()))
    assert q.row.state=='CHARGED'


def test_pin_or_insufficient_lease_never_consumes_a_fixture_or_quota():
    from backend.app.providers.amazon.asa_native import OfflineASAHTTP
    wire=OfflineASAHTTP([HTTPResponse(b'{}')]);q=QuotaDouble()
    wrong=replace(request(),context=OfferContext(tracking=AmazonTrackingScope(TrackingMode.PIN_SPECIFIC,'700001')))
    for req,c in [(wrong,claim()),(request(),claim(74))]:
        with pytest.raises(TransportFailure):asyncio.run(wire._perform(req,ledger=q,claim=c))
    assert not q.calls and wire.remaining==1


def test_response_echo_of_a_key_is_not_returned_to_a_caller():
    from backend.app.providers.amazon.asa_native import OfflineASAHTTP
    key='SYNTHETIC_ASA_QUERY_SECRET';q=QuotaDouble()
    wire=OfflineASAHTTP([HTTPResponse(('{"echo":"'+key+'"}').encode(),headers=(('Asa-Cost','5'),))],key=key)
    with pytest.raises(TransportFailure) as error:asyncio.run(wire._perform(request(),ledger=q,claim=claim()))
    assert key not in repr(error.value) and q.row.state=='CHARGED'


def test_json_escaped_key_echo_is_also_rejected():
    from backend.app.providers.amazon.asa_native import OfflineASAHTTP
    key='SYNTHETIC_ASA_QUERY_SECRET';q=QuotaDouble()
    body=('{"echo":"'+''.join('\\u%04x'%ord(c) for c in key)+'"}').encode()
    wire=OfflineASAHTTP([HTTPResponse(body,headers=(('Asa-Cost','5'),))],key=key)
    with pytest.raises(TransportFailure):asyncio.run(wire._perform(request(),ledger=q,claim=claim()))
    assert q.row.state=='CHARGED'


@pytest.mark.parametrize('key,echo',[
    ('ABC/DEF','ABC%2fDEF'),('SYNTHETIC_SECRET','%53YNTHETIC_SECRET'),
    ('ABC/DEF','ABC%252fDEF'),('ABC/DEF','ABC&#x2f;DEF'),
])
def test_noncanonical_or_nested_encoded_key_echo_is_rejected(key,echo):
    from backend.app.providers.amazon.asa_native import OfflineASAHTTP
    import json
    wire=OfflineASAHTTP([HTTPResponse(json.dumps({'title':echo}).encode(),headers=(('Asa-Cost','5'),))],key=key)
    q=QuotaDouble()
    with pytest.raises(TransportFailure):asyncio.run(wire._perform(request(),ledger=q,claim=claim()))
    assert q.row.state=='CHARGED'


def test_tls_proxy_retry_and_timeout_policy_is_inherited_without_url_logging(monkeypatch):
    from backend.app.providers.amazon.asa_native import ASAProviderHTTP
    from backend.app.providers.amazon.http_policy import HTTPBudget
    options=[]
    def transport(**kw):options.append(kw);return httpx2.MockTransport(lambda req:httpx2.Response(200))
    monkeypatch.setattr(httpx2,'AsyncHTTPTransport',transport)
    async def check():
        async with ASAProviderHTTP._client(HTTPBudget()) as client:
            assert client.follow_redirects is False and client.trust_env is False
    asyncio.run(check())
    assert options[0]['verify'] is True and options[0]['trust_env'] is False
    assert options[0]['proxy'] is None and options[0]['retries']==0


def test_prior_log_record_factory_never_receives_a_raw_key(monkeypatch):
    from backend.app.providers.amazon.asa_native import OfflineASAHTTP
    key='SYNTHETIC_ASA_QUERY_SECRET';seen=[]
    previous=logging.getLogRecordFactory()
    def observer(*args,**kwargs):seen.append(repr((args,kwargs)));return previous(*args,**kwargs)
    wire=OfflineASAHTTP([HTTPResponse(b'{}',headers=(('Asa-Cost','5'),))],key=key)
    original=wire._reply
    async def reply(req):
        logging.getLogger('httpx2').warning('HTTP Request: %s',req.url)
        return await original(req)
    monkeypatch.setattr(wire,'_reply',reply)
    logging.setLogRecordFactory(observer)
    try:asyncio.run(wire._perform(request(),ledger=QuotaDouble(),claim=claim()))
    finally:logging.setLogRecordFactory(previous)
    assert seen and all(key not in row for row in seen)


def test_prepare_and_inspect_helper_do_not_run_when_imported():
    from tools import asa_first_request as helper
    assert callable(helper.preflight) and callable(helper.inspect)
    assert callable(helper.prepare) and callable(helper.main)


def test_default_app_has_no_asa_private_routes_or_configuration_switch():
    from backend.app.main import create_app
    for app in [create_app(),create_app(asa_private=True),create_app(tracking_preview=True)]:
        assert not any('asa-private' in path for path in app.openapi()['paths'])
    app=create_app(tracking_preview=True,asa_private=True)
    assert len([p for p in app.openapi()['paths'] if 'asa-private' in p])==4
