"""Exact USD accounting contracts; synthetic inputs only, no accounts or IO."""
from datetime import timedelta
from uuid import uuid4

import httpx2
import pytest


@pytest.mark.parametrize('text,expected', [('0',0),('0.000001',1),('0.0115',11500),
    ('0.988500',988500),('1',1000000),('1.000000',1000000)])
def test_usd_parser_preserves_every_supported_decimal(text, expected):
    from backend.app.quotas.usd import usd_micros
    assert usd_micros(text) == expected


@pytest.mark.parametrize('value', ['', ' 0.01', '0.01 ', '+0.1', '-0', '-0.01', '00.1',
    '.1', '1.', '1e-2', 'NaN', 'Infinity', '$1.00', '1,00', '０.1', '0.0000001',
    '0.0115000', '1.000001', '9'*100, 0.0115, 1, None, True])
def test_usd_parser_rejects_unverifiable_values_without_rounding(value):
    from backend.app.quotas.usd import usd_micros
    with pytest.raises(ValueError): usd_micros(value)


def policy(**changes):
    from backend.tests.test_amazon_adapters import NOW
    from backend.app.quotas.usd import ClairUSDWindow
    values = dict(starts_at=NOW-timedelta(hours=1), ends_at=NOW+timedelta(days=1),
        verified_at=NOW, verified_until=NOW+timedelta(hours=1), free_grant_usd='1',
        verified_remaining_usd='0.9885', cap_usd='0.10', request_cost_usd='0.0115',
        evidence_id=uuid4(), entitlement_verified=True, boundary_verified=True, paid_spend_blocked=True)
    return ClairUSDWindow(**(values|changes))


def test_usd_window_has_explicit_money_units_and_no_automatic_entitlement():
    row = policy().window_values()
    assert row['provider_id'] == 'clair' and row['billing_unit'] == 'USD_MICROS'
    assert (row['free_grant'],row['verified_remaining'],row['cap'],row['unit_cost']) == (1000000,988500,100000,11500)


@pytest.mark.parametrize('changes', [{'cap_usd':'1'}, {'cap_usd':'0.001'},
    {'verified_remaining_usd':'0.01'}, {'request_cost_usd':'0'}, {'free_grant_usd':'2'},
    {'paid_spend_blocked':False}, {'boundary_verified':False}])
def test_usd_window_requires_verified_finite_conservative_budget(changes):
    with pytest.raises(ValueError): policy(**changes)


def headers(**changes):
    return httpx2.Headers({'X-Balance-Remaining-USD':'0.977', 'X-Request-Cost-USD':'0.0115',
        'RateLimit-Limit':'10','RateLimit-Remaining':'9'}|changes)


def test_usd_header_contract_accepts_fractional_cost_and_zero_final_balance():
    from backend.app.quotas.usd import validate_usd_headers, USDBilling
    validate_usd_headers(headers(),USDBilling(11500,977000))
    validate_usd_headers(headers(**{'X-Balance-Remaining-USD':'0'}),USDBilling(11500,0))
    validate_usd_headers(headers(**{'RateLimit-Remaining':'0'}),USDBilling(11500,977000))


@pytest.mark.parametrize('change', [
    {'X-Balance-Remaining-USD':'0.97'}, {'X-Balance-Remaining-USD':'1'},
    {'X-Request-Cost-USD':'0.001'}, {'X-Request-Cost-USD':'0.02'},
    {'X-Request-Cost-USD':'0'}, {'X-Balance-Remaining-USD':'-0.01'},
    {'X-Request-Cost-USD':'0.0115001'}, {'RateLimit-Limit':'100'},
    {'RateLimit-Remaining':'11'}, {'RateLimit-Remaining':'-1'},
    {'X-Credits-Remaining':'199'},
])
def test_conflicting_billing_or_rate_diagnostics_stop_instead_of_reconciling(change):
    from backend.app.quotas.usd import validate_usd_headers, USDBilling
    from backend.app.providers.amazon.transport import TransportFailure
    with pytest.raises(TransportFailure): validate_usd_headers(headers(**change),USDBilling(11500,977000))


@pytest.mark.parametrize('name', ['X-Balance-Remaining-USD','X-Request-Cost-USD',
    'RateLimit-Limit','RateLimit-Remaining'])
def test_missing_or_duplicate_usd_diagnostics_fail_closed(name):
    from backend.app.quotas.usd import validate_usd_headers, USDBilling
    from backend.app.providers.amazon.transport import TransportFailure
    missing = headers(); del missing[name]
    duplicate = httpx2.Headers(list(headers().multi_items())+[(name,headers()[name])])
    for value in (missing,duplicate):
        with pytest.raises(TransportFailure): validate_usd_headers(value,USDBilling(11500,977000))


def test_usd_migration_keeps_sixteen_historical_billing_shapes_unchanged():
    from alembic.script import ScriptDirectory
    from backend.app.database import migrations as m
    assert ScriptDirectory.from_config(m.alembic_config()).get_heads() == ['20261225_0036']
    for revision in (r for r in m.REVISION_TABLES if r not in {'20261023_0017','20261024_0018','20261025_0019','20261025_0020','20261025_0021','20261027_0022','20261027_0023','20261028_0024','20261029_0025','20261101_0026', '20261223_0027','20261224_0028','20261224_0029','20261224_0030','20261224_0031','20261224_0032','20261224_0033','20261224_0034','20261225_0035',m.REVISION}):
        old = m.metadata_for_revision(revision)
        for name in ('provider_quota_windows','provider_quota_reservations'):
            if 'stocktracker.'+name in old.tables:
                assert 'billing_unit' not in old.tables['stocktracker.'+name].c
    for revision in ('20261023_0017', '20261024_0018', '20261025_0019', '20261025_0020', m.REVISION):
        assert all('billing_unit' in m.metadata_for_revision(revision).tables['stocktracker.'+name].c
            for name in ('provider_quota_windows','provider_quota_reservations'))
    latest = m.metadata_for_revision(m.REVISION)
    assert all('billing_unit' in latest.tables['stocktracker.'+name].c
        for name in ('provider_quota_windows','provider_quota_reservations'))
    old = m.metadata_for_revision('20261023_0016')
    assert 'source_origin' in old.tables['stocktracker.real_check_jobs'].c
    assert len(old.tables) == 22 and len(latest.tables) ==40
    previous=m.metadata_for_revision('20261023_0017')
    assert len(previous.tables)==22 and all('billing_unit' in previous.tables['stocktracker.'+name].c for name in ('provider_quota_windows','provider_quota_reservations'))


def test_native_prepare_requires_usd_window_before_secret_lookup(monkeypatch):
    from types import SimpleNamespace
    from backend.app.providers.amazon.production import ClairProviderHTTP
    from backend.app.quotas.service import QuotaDenied
    from backend.tests.test_clair_secure_offline import request
    wire=ClairProviderHTTP()
    def no_usd(): raise QuotaDenied('VERIFIED_USD_WINDOW_REQUIRED')
    wire._bound=SimpleNamespace(preflight=lambda:None,usd_billing=no_usd)
    def secret(*args): pytest.fail('Credit-only native attempt reached secret source')
    monkeypatch.setattr(wire._credentials,'resolve',secret)
    with pytest.raises(QuotaDenied,match='USD_WINDOW'): wire._prepare(request())


@pytest.mark.parametrize('change', ['window_id','units','billing_unit','provider_id','request_id'])
def test_usd_receipt_must_match_actual_approved_window_and_debit(change):
    from dataclasses import replace
    from backend.app.quotas.domain import Receipt,State
    from backend.app.quotas.usd import usd_receipt_valid,USDBilling
    window,key=uuid4(),uuid4()
    expected=USDBilling(11500,988500,window)
    receipt=Receipt(uuid4(),window,key,'clair',11500,State.RESERVED,False,'USD_MICROS')
    assert usd_receipt_valid(receipt,key,State.RESERVED,expected)
    values={'window_id':uuid4(),'units':1,'billing_unit':'LEGACY_UNITS',
        'provider_id':'amazon-scraper-api','request_id':uuid4()}
    assert not usd_receipt_valid(replace(receipt,**{change:values[change]}),key,State.RESERVED,expected)
