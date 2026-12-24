"""Synthetic responses only; response diagnostics never contain provider values."""
import asyncio
from pathlib import Path
import pytest

from backend.app.providers.amazon.transport import HTTPResponse,TransportFailure
from backend.tests.test_amazon_secure_http import no_network,claim
from backend.tests.test_amazon_adapters import QuotaDouble
from backend.tests.test_asa_native import request


def test_unrelated_long_header_does_not_invalidate_canonical_cost():
    from backend.app.providers.amazon.asa_contract import confirmed_standard_cost
    raw=HTTPResponse(b'{}',headers=(('Asa-Cost','5'),('X-Unrelated','x'*768)))
    assert confirmed_standard_cost(raw)


def test_missing_cost_has_a_static_response_rejection_code():
    from backend.app.providers.amazon.asa_native import OfflineASAHTTP
    wire=OfflineASAHTTP([HTTPResponse(b'{}')]);ledger=QuotaDouble()
    with pytest.raises(TransportFailure) as error:
        asyncio.run(wire._perform(request(),ledger=ledger,claim=claim()))
    assert getattr(error.value,'rejection',None)=='ASA_RESPONSE:HEADERS:COST_MISSING'
    assert ledger.row.state=='UNCERTAIN'


@pytest.mark.parametrize('cost',['5','05','5.0','+5','-5','15',' 5','5 ','NaN','Infinity','',None,5,True,'۵'])
def test_only_exact_canonical_five_credit_cost_is_accepted(cost):
    from backend.app.providers.amazon.asa_contract import standard_cost_rejection
    raw=HTTPResponse(b'{}',headers=() if cost is None else (('Asa-Cost',cost),))
    assert (standard_cost_rejection(raw) is None)==(type(cost) is str and cost=='5')


@pytest.mark.parametrize('raw,reason,billing',[
    (HTTPResponse(b'{}',headers=(('Asa-Cost','5'),('asa-cost','5'))),'HEADERS:COST_DUPLICATE','UNCERTAIN'),
    (HTTPResponse(b'{}',headers=(('Asa-Cost','5.0'),)),'HEADERS:COST_INVALID','UNCERTAIN'),
    (HTTPResponse(b'{}',headers=(('Asa-Cost','5'),('X-Other','x'*8193))),'HEADERS:LIMIT','UNCERTAIN'),
    (HTTPResponse(b'{}',headers=(('Asa-Cost','5'),('X-Other','x'*32769))),'HEADERS:LIMIT','UNCERTAIN'),
    (HTTPResponse(b'{}',headers=(('Asa-Cost','5'),)*65),'HEADERS:LIMIT','UNCERTAIN'),
    (HTTPResponse(b'{}',content_type='text/html',headers=(('Asa-Cost','5'),)),'HEADERS:CONTENT_TYPE','UNCERTAIN'),
    (HTTPResponse(b'{}',content_encoding='gzip',headers=(('Asa-Cost','5'),)),'HEADERS:CONTENT_ENCODING','UNCERTAIN'),
    (HTTPResponse(b'{}',headers=(('Asa-Cost','5'),('Content-Type','application/json'))),'HEADERS:CONTENT_TYPE','UNCERTAIN'),
    (HTTPResponse(b'{}',headers=(('Asa-Cost','5'),('Content-Length','a'))),'HEADERS:CONTENT_LENGTH','UNCERTAIN'),
    (HTTPResponse(b'{}',headers=(('Asa-Cost','5'),('Content-Length','600000'))),'BODY:LIMIT','UNCERTAIN'),
    (HTTPResponse(b'{}',headers=(('Asa-Cost','5'),('Content-Length','1'))),'BODY:LENGTH_MISMATCH','UNCERTAIN'),
    (HTTPResponse(b'x'*(512*1024+1),headers=(('Asa-Cost','5'),)),'BODY:LIMIT','UNCERTAIN'),
    (HTTPResponse(b'{bad',headers=(('Asa-Cost','5'),)),'DECODE:INVALID_JSON','CHARGED'),
    (HTTPResponse(b'[]',headers=(('Asa-Cost','5'),)),'DECODE:INVALID_JSON','CHARGED'),
    (HTTPResponse(b'{"a":1,"a":2}',headers=(('Asa-Cost','5'),)),'DECODE:INVALID_JSON','CHARGED'),
    (HTTPResponse(b'{}',headers=(('Asa-Cost','5'),('Asa-Source-Status','403'))),'HEADERS:SOURCE_STATUS','UNCERTAIN'),
    (HTTPResponse(b'{}',headers=(('Asa-Cost','5'),('Asa-Resolved-Url','https://amazon.in/dp/B0DRD8D59Z'))),'HEADERS:SOURCE_IDENTITY','UNCERTAIN'),
    (HTTPResponse(b'{}',status=504,headers=(('Asa-Cost','5'),)),'HTTP:STATUS','UNCERTAIN'),
])
def test_wire_rejection_codes_and_conservative_billing_are_separate(raw,reason,billing):
    from backend.app.providers.amazon.asa_native import OfflineASAHTTP
    wire=OfflineASAHTTP([raw]);ledger=QuotaDouble()
    with pytest.raises(TransportFailure) as error:
        asyncio.run(wire._perform(request(),ledger=ledger,claim=claim()))
    assert str(error.value.rejection)=='ASA_RESPONSE:'+reason
    assert ledger.row.state==billing and len(str(error.value.rejection))<80


@pytest.mark.parametrize('location',['header','json','encoded_json'])
def test_rejection_diagnostics_never_contain_synthetic_secrets(location,caplog):
    import json,traceback
    from urllib.parse import quote
    from backend.app.providers.amazon.asa_native import OfflineASAHTTP
    secret='SYNTHETIC_QUERY_SECRET/ONLY'
    raw=HTTPResponse(b'{}',headers=(('Asa-Cost','5'),('X-Other',secret))) if location=='header' else HTTPResponse(
        json.dumps({'title':secret if location=='json' else quote(secret,safe='')}).encode(),headers=(('Asa-Cost','5'),))
    wire=OfflineASAHTTP([raw],key=secret);ledger=QuotaDouble()
    with pytest.raises(TransportFailure) as error:
        asyncio.run(wire._perform(request(),ledger=ledger,claim=claim()))
    assert str(error.value.rejection)=='ASA_RESPONSE:VALIDATION:CREDENTIAL_ECHO'
    assert secret not in repr(error.value) and secret not in ''.join(traceback.format_exception(error.value))
    assert secret not in caplog.text and ledger.row.state=='CHARGED'


@pytest.mark.parametrize('value',['https://private.invalid/?api_key=SECRET','ASA_RESPONSE:HEADERS:SECRET',
    'ASA_RESPONSE:HEADERS:COST_MISSING\nSECRET',None,{},'x'*10000])
def test_untrusted_diagnostic_text_is_never_whitelisted(value):
    from backend.app.providers.amazon.response_diagnostics import safe_asa_response_detail
    assert safe_asa_response_detail('amazon-scraper-api',value) is None


@pytest.mark.parametrize('value',['bad\r\nvalue','bad\x00value','bad\x7fvalue','non-ASCII-é'])
def test_existing_ascii_and_control_character_header_guards_remain(value):
    from backend.app.providers.amazon.asa_contract import standard_cost_rejection
    assert str(standard_cost_rejection(HTTPResponse(b'{}',headers=(('Asa-Cost','5'),('X-Unrelated',value)))))=='ASA_RESPONSE:HEADERS:FORMAT'


def test_diagnostic_allowlist_is_finite_provider_scoped_and_unforgeable_by_constructor():
    from backend.app.providers.amazon.response_diagnostics import ResponseRejection,safe_asa_response_detail
    for reason in ResponseRejection:
        assert len(reason.value)<80 and safe_asa_response_detail('amazon-scraper-api',reason.value)==reason.value
        assert safe_asa_response_detail('clair',reason.value) is None
    with pytest.raises(ValueError):TransportFailure(rejection='https://private.invalid/?api_key=SECRET')


def test_valid_long_header_fixture_passes_wire_without_exposing_header_data():
    from backend.app.providers.amazon.asa_native import OfflineASAHTTP
    body=Path('backend/tests/fixtures/amazon/asa_available.json').read_bytes()
    wire=OfflineASAHTTP([HTTPResponse(body,headers=(('Asa-Cost','5'),('X-Other','x'*768)))])
    ledger=QuotaDouble();result=asyncio.run(wire._perform(request(),ledger=ledger,claim=claim()))
    assert result.body==body and ledger.row.state=='CHARGED'
    assert 'x'*100 not in repr(result)
