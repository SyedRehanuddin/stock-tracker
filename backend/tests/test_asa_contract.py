"""Documented ASA response replay only; no provider credentials or networking."""
from dataclasses import replace
import json

import pytest

from backend.app.providers.amazon.transport import HTTPResponse, OfflineTransport
from backend.tests.test_amazon_adapters import (
    IDENTITY, NOW, FIXTURES, QuotaDouble, setup, forbid_provider_network,
)


def test_documented_cost_is_distinct_from_unverified_billing_or_rate_counters():
    from backend.app.providers.amazon.asa_contract import confirmed_standard_cost
    assert confirmed_standard_cost(HTTPResponse(b'{}', headers=(('Asa-Cost','5'),)))
    assert not confirmed_standard_cost(HTTPResponse(b'{}'))
    assert not confirmed_standard_cost(HTTPResponse(b'{}',headers=(('Asa-Cost','0'),)))


def test_documented_mode_does_not_release_or_publish_missing_cost_evidence():
    from backend.app.providers.amazon.adapters import AmazonScraperAdapter
    adapter,ledger,transport,context=setup()
    strict=AmazonScraperAdapter(transport=transport,ledger=ledger,documented_billing=True)
    result=strict.check(IDENTITY,context)
    assert result.availability=='UNKNOWN' and result.price is None
    assert ledger.row.state=='UNCERTAIN'


def strict(raw, *, ledger=None):
    from backend.app.providers.amazon.adapters import AmazonScraperAdapter
    _,q,transport,context=setup(raw=raw,ledger=ledger)
    adapter=AmazonScraperAdapter(transport=transport,ledger=q,documented_billing=True,clock=lambda:NOW)
    return adapter,q,transport,context


def product_response(**changes):
    data=json.loads((FIXTURES/'asa_available.json').read_text(encoding='utf-8'))
    data.update(asin_in_url=IDENTITY.product_id,url='https://www.amazon.in/dp/'+IDENTITY.product_id)
    data.update(changes)
    return HTTPResponse(json.dumps(data).encode(),headers=(('Asa-Cost','5'),))


@pytest.mark.parametrize('cost',['0','05','5.0','+5','-5','15',' 5','5 ','NaN','Infinity','9999999999','',None,5,True])
def test_noncanonical_or_premium_cost_never_confirms_stock_or_refunds(cost):
    raw=replace(product_response(),headers=(('Asa-Cost',cost),))
    adapter,q,_,context=strict(raw)
    result=adapter.check(IDENTITY,context)
    assert result.availability=='UNKNOWN' and result.price is None and q.row.state=='UNCERTAIN'
    assert q.calls==['reserve','dispatch',('settle','UNCERTAIN')]


@pytest.mark.parametrize('headers',[
    (), (('Asa-Cost','5'),('asa-cost','5')), (('Asa-Cost','5'),('Asa-Cost','0')),
    (('RateLimit-Limit','5'),), (('X-Credits-Remaining','5000'),),
    (('Asa-Cost','5\r\nprivate'),), (('Bad Name','x'),('Asa-Cost','5')),
    (('Asa-Cost','5'),('X-Foo','x'*8193)), [('Asa-Cost','5')],
    (['Asa-Cost','5'],), (('Asa-Cost','5'),)*65,
])
def test_duplicate_missing_injected_or_unbounded_headers_fail_closed(headers):
    adapter,q,_,context=strict(replace(product_response(),headers=headers))
    result=adapter.check(IDENTITY,context)
    assert result.availability=='UNKNOWN' and q.row.state=='UNCERTAIN'
    assert 'private' not in result.error.message


def test_unrelated_513_character_header_is_compatible_without_changing_cost():
    adapter,q,_,context=strict(replace(product_response(),headers=(('Asa-Cost','5'),('X-Foo','x'*513))))
    result=adapter.check(IDENTITY,context)
    assert result.availability=='AVAILABLE' and q.row.state=='CHARGED' and q.row.units==5


def test_rates_and_balances_cannot_expand_the_standard_credit_debit():
    headers=(('asa-cost','5'),('Asa-Concurrency','1/50'),('Asa-Rps','1/2'),('X-Credits-Remaining','999999'))
    adapter,q,_,context=strict(replace(product_response(),headers=headers))
    result=adapter.check(IDENTITY,context)
    assert result.availability=='AVAILABLE' and q.row.units==5 and q.row.state=='CHARGED'
    assert result.comparison.verified_pin is None and result.metadata.rating.ratings_count is None


@pytest.mark.parametrize('changes',[
    {'asin':'B0DRD8D59Z'}, {'asin_in_url':'B0DRD8D59Z'},
    {'url':'https://www.amazon.in/dp/B0DRD8D59Z'},
    {'url':'https://www.amazon.com/dp/B0GQTSHLLR'},
    {'url':'https://www.amazon.in.evil.invalid/dp/B0GQTSHLLR'},
    {'url':'https://user@www.amazon.in/dp/B0GQTSHLLR'},
    {'url':'http://www.amazon.in/dp/B0GQTSHLLR'}, {'url':'B0GQTSHLLR'},
    {'url':True}, {'currency':'USD'}, {'price':-1}, {'stock':'not sure'},
])
def test_conflicting_identity_marketplace_or_product_evidence_never_creates_stock(changes):
    adapter,q,_,context=strict(product_response(**changes))
    result=adapter.check(IDENTITY,context)
    assert result.availability=='UNKNOWN' and result.price is None and q.row.state=='CHARGED'


@pytest.mark.parametrize('status',[401,402,403,404,408,422,429,500,502,504])
def test_published_free_errors_retain_uncertainty_without_retries(status):
    raw=HTTPResponse(b'{"error":"private detail"}',status=status,headers=(('Asa-Cost','0'),))
    adapter,q,transport,context=strict(raw)
    result=adapter.check(IDENTITY,context)
    assert result.availability=='UNKNOWN' and q.row.state=='UNCERTAIN'
    with pytest.raises(RuntimeError,match='EXHAUSTED'):transport.exchange(None)
    assert 'private' not in result.error.message


@pytest.mark.parametrize('body',[b'{bad',b'null',b'{"error":"upstream"}',b'{"asin":1,"asin":2}'])
def test_billable_success_with_invalid_json_or_extraction_is_unknown(body):
    adapter,q,_,context=strict(HTTPResponse(body,headers=(('Asa-Cost','5'),)))
    assert adapter.check(IDENTITY,context).availability=='UNKNOWN'
    assert q.row.state=='CHARGED'


def test_valid_unavailable_is_billable_null_price_not_zero_or_a_fallback():
    from backend.app.providers import ProductIdentity
    raw=HTTPResponse((FIXTURES/'asa_unavailable.json').read_bytes(),headers=(('Asa-Cost','5'),))
    adapter,q,_,context=strict(raw)
    result=adapter.check(ProductIdentity('amazon-in','B0DRD8D59Z'),context)
    assert result.availability=='UNAVAILABLE' and result.successful and result.price is None
    assert q.row.state=='CHARGED' and result.comparison.verified_pin is None


def test_optional_metadata_never_invents_history_reviews_or_delivery_evidence():
    raw=product_response(price_strikethrough=None,images=['javascript:unsafe'],rating=None,
        reviews_count=100,highest_price=999999,last_updated='2099-01-01',delivery_location='Kolkata 700001')
    adapter,q,_,context=strict(raw)
    result=adapter.check(IDENTITY,context)
    assert result.availability=='AVAILABLE' and result.metadata is None
    assert result.observed_at==NOW and result.comparison.verified_pin is None


def test_documented_success_reuses_validated_image_reference_and_reference_price_only():
    adapter,q,_,context=strict(product_response())
    result=adapter.check(IDENTITY,context)
    assert result.price.amount==4013 and result.price.currency=='INR'
    assert result.metadata.reference_price.price.amount==4999
    assert result.metadata.image.url.startswith('https://m.media-amazon.com/')
    assert result.metadata.rating.value==__import__('decimal').Decimal('4.2')


def test_timeouts_and_oversized_responses_do_not_invent_stock():
    from backend.app.providers.amazon.transport import OfflineFailure
    for raw in (OfflineFailure.TIMEOUT,HTTPResponse(b'x'*(512*1024+1),headers=(('Asa-Cost','5'),))):
        adapter,q,_,context=strict(raw)
        result=adapter.check(IDENTITY,context)
        assert result.availability=='UNKNOWN' and result.price is None
        assert q.row.state==('UNCERTAIN' if raw is OfflineFailure.TIMEOUT else 'CHARGED')


def test_pin_mode_cannot_reserve_general_asa_quota():
    from backend.app.providers import AmazonTrackingScope,OfferContext,TrackingMode
    adapter,q,transport,context=strict(product_response())
    wrong=OfferContext(tracking=AmazonTrackingScope(TrackingMode.PIN_SPECIFIC,'700001'))
    assert adapter.check(IDENTITY,wrong).availability=='UNKNOWN' and not q.calls
    assert transport.exchange(None).status==200


def test_native_asa_contract_is_blocked_before_secret_or_transport_access():
    from backend.app.providers.amazon.http_policy import provider_contract
    from backend.app.providers.amazon.secure_http import SecureHTTPTransport
    from backend.app.providers.amazon.transport import ProductRequest,TransportFailure
    class ForbiddenSecret:
        def resolve(self,provider):pytest.fail('Unverified ASA contract resolved credentials')
    _,_,_,context=strict(product_response())
    wire=SecureHTTPTransport(ForbiddenSecret())
    request=ProductRequest('amazon-scraper-api',IDENTITY,context)
    with pytest.raises(TransportFailure):provider_contract('amazon-scraper-api')
    with pytest.raises(TransportFailure):wire._prepare(request)
    coroutine=wire.exchange(request)
    try:
        with pytest.raises(TransportFailure):coroutine.send(None)
    finally:coroutine.close()


def test_replay_factory_cannot_be_pointed_at_development_or_accept_truthy_flags():
    from types import SimpleNamespace
    from backend.app.real_checks.execution import OfflineCheckExecutor
    for target,flag in [(SimpleNamespace(name='dev'),True),(SimpleNamespace(name='test'),1)]:
        with pytest.raises(ValueError):
            OfflineCheckExecutor(target,OfflineTransport([product_response()]),asa_documented=flag)
