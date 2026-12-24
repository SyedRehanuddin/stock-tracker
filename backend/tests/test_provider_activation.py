"""Production preparation without credentials, DNS or external HTTP."""
import asyncio
import socket
from datetime import timedelta
from uuid import uuid4

import pytest

from backend.app.providers.amazon.transport import TransportFailure


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    runner = asyncio.Runner(); runner.get_loop()
    def denied(*args, **kwargs): pytest.fail('Provider preparation attempted network/DNS')
    monkeypatch.setattr(socket, 'getaddrinfo', denied)
    monkeypatch.setattr(socket.socket, 'connect', denied)
    monkeypatch.setattr(asyncio, 'run', runner.run)
    yield
    runner.close()


def test_secret_source_is_lazy_fixed_server_only_and_has_no_default(monkeypatch):
    from backend.app.providers.amazon.production import ClairCredentialSource
    monkeypatch.delenv('STOCKTRACKER_CLAIR_API_KEY', raising=False)
    source = ClairCredentialSource()
    with pytest.raises(TransportFailure): source.resolve('clair')
    monkeypatch.setenv('STOCKTRACKER_CLAIR_API_KEY', 'OFFLINE_TEST_KEY')
    assert source.resolve('clair').value == 'OFFLINE_TEST_KEY'
    assert 'OFFLINE_TEST_KEY' not in repr(source.resolve('clair'))
    with pytest.raises(TransportFailure): source.resolve('amazon-scraper-api')


@pytest.mark.parametrize('value', ['', 'bad\nheader', 'bad\rheader', 'a'*513, 'clé'])
def test_invalid_secret_has_static_error_without_echo(monkeypatch, value):
    from backend.app.providers.amazon.production import ClairCredentialSource
    monkeypatch.setenv('STOCKTRACKER_CLAIR_API_KEY', value)
    with pytest.raises(TransportFailure) as caught: ClairCredentialSource().resolve('clair')
    assert str(caught.value) == 'TEMPORARY_FAILURE'


def test_native_transport_cannot_be_called_with_an_unbound_quota_or_public_exchange(monkeypatch):
    from backend.app.providers.amazon.production import ClairProviderHTTP
    from backend.tests.test_clair_secure_offline import request, fixture
    from backend.tests.test_amazon_secure_http import claim
    from backend.tests.test_amazon_adapters import QuotaDouble
    wire = ClairProviderHTTP()
    def forbidden(*args): pytest.fail('Refused request accessed a secret')
    monkeypatch.setattr(wire._credentials, 'resolve', forbidden)
    with pytest.raises(TransportFailure): asyncio.run(wire.exchange(request()))
    with pytest.raises(TransportFailure):
        asyncio.run(wire._perform(request(), ledger=QuotaDouble(), claim=claim()))


def test_schema_preserves_historical_offline_jobs_and_adds_closed_controls():
    from alembic.script import ScriptDirectory
    from backend.app.database import migrations as m
    scripts = ScriptDirectory.from_config(m.alembic_config())
    assert scripts.get_heads() == ['20261224_0031']
    old = m.metadata_for_revision('20261021_0015')
    new = m.metadata_for_revision(m.REVISION)
    assert 'stocktracker.provider_execution_controls' not in old.tables
    assert 'stocktracker.provider_execution_controls' in new.tables
    assert 'source_origin' not in old.tables['stocktracker.real_check_jobs'].c
    assert 'source_origin' in new.tables['stocktracker.real_check_jobs'].c
    assert 'ck_real_check_jobs_kind' in {str(c.name) for c in old.tables['stocktracker.real_check_jobs'].constraints}
    assert all('ck_real_check_jobs_ck_' not in str(c.name) for c in old.tables['stocktracker.real_check_jobs'].constraints)


def test_additive_migration_uses_exact_existing_check_name():
    from io import StringIO
    from alembic import command
    from backend.app.database import migrations as m
    output = StringIO()
    command.upgrade(m.alembic_config(output_buffer=output), '20261021_0015:20261023_0016', sql=True)
    assert 'DROP CONSTRAINT ck_real_check_jobs_kind' in output.getvalue()
    assert 'ck_real_check_jobs_ck_' not in output.getvalue()


@pytest.mark.parametrize('headers', [
    {}, {'X-Credits-Remaining':'0'}, {'X-Credits-Remaining':'200'},
    {'X-Credits-Remaining':'199', 'RateLimit-Limit':'5'},
    {'X-Credits-Remaining':'199', 'RateLimit-Remaining':'0'},
    {'X-Credits-Remaining':'199', 'RateLimit-Limit':'10', 'RateLimit-Remaining':'11'},
    {'X-Credits-Remaining':'199', 'RateLimit-Remaining':'999999999'},
    {'X-Credits-Remaining':'not-a-number'},
    [('X-Credits-Remaining','199'), ('X-Credits-Remaining','199')],
    {'X-Credits-Remaining':'9'*10},
])
def test_native_balance_or_plan_anomalies_fail_closed(headers):
    import httpx2
    from types import SimpleNamespace
    from backend.app.providers.amazon.production import ClairProviderHTTP
    wire = ClairProviderHTTP()
    from backend.app.quotas.usd import USDBilling
    wire._bound = SimpleNamespace(usd_billing=lambda: USDBilling(11500,977000))
    with pytest.raises(TransportFailure): wire._check_headers(httpx2.Headers(headers))


def test_native_safe_diagnostics_never_replenish_quota_or_store_raw_headers():
    import httpx2
    from types import SimpleNamespace
    from backend.app.providers.amazon.production import ClairProviderHTTP
    wire = ClairProviderHTTP(); calls = []
    from backend.app.quotas.usd import USDBilling
    wire._bound = SimpleNamespace(usd_billing=lambda: calls.append('read') or USDBilling(11500,977000))
    wire._check_headers(httpx2.Headers({'X-Balance-Remaining-USD':'0.977','X-Request-Cost-USD':'0.0115',
        'RateLimit-Limit':'10', 'RateLimit-Remaining':'9', 'X-Request-ID':'IGNORED_PROVIDER_DETAIL'}))
    assert calls == ['read'] and 'IGNORED_PROVIDER_DETAIL' not in repr(wire)


def test_provider_bound_ledger_rejects_test_doubles_and_offline_executors_reject_native():
    from backend.app.real_checks.provider_execution import _ProviderBoundQuota
    from backend.app.real_checks.clair_offline import OfflineClairExecutor
    from backend.app.real_checks.execution import OfflineCheckExecutor
    from backend.app.providers.amazon.production import ClairProviderHTTP
    from backend.tests.test_amazon_secure_http import claim
    with pytest.raises(ValueError): _ProviderBoundQuota(None, None, claim())
    for executor in (OfflineClairExecutor, OfflineCheckExecutor):
        with pytest.raises(ValueError): executor(None, ClairProviderHTTP())


def test_native_client_construction_retains_tls_proxy_and_retry_security(monkeypatch):
    import httpx2
    from backend.app.providers.amazon.production import ClairProviderHTTP
    from backend.app.providers.amazon.http_policy import HTTPBudget
    original = httpx2.AsyncHTTPTransport
    seen = []
    def factory(**kwargs):
        seen.append(kwargs); return original(**kwargs)
    monkeypatch.setattr(httpx2, 'AsyncHTTPTransport', factory)
    client = ClairProviderHTTP._client(HTTPBudget())
    assert seen[0]['verify'] is True and seen[0]['trust_env'] is False
    assert seen[0]['proxy'] is None and seen[0]['retries'] == 0
    assert client.follow_redirects is False and client.trust_env is False
    asyncio.run(client.aclose())


def test_native_client_guard_rejects_an_in_memory_client():
    import httpx2
    from backend.app.providers.amazon.production import ClairProviderHTTP
    client = httpx2.AsyncClient(transport=httpx2.MockTransport(lambda _: pytest.fail('No request allowed')))
    with pytest.raises(TransportFailure): ClairProviderHTTP()._check_client(client)
    asyncio.run(client.aclose())


@pytest.mark.parametrize('change', ['asin', 'pin'])
def test_native_boundary_binds_request_to_claim_before_secret_or_quota(monkeypatch, change):
    from dataclasses import replace
    from types import SimpleNamespace
    from backend.app.providers import AmazonTrackingScope, ProductIdentity, TrackingMode
    from backend.app.providers.amazon.production import ClairProviderHTTP
    from backend.app.quotas.service import QuotaLedger
    from backend.app.real_checks.provider_execution import ProviderChecks, _ProviderBoundQuota
    from backend.tests.test_amazon_secure_http import claim
    from backend.tests.test_clair_secure_offline import request
    # Pure admission test: actual classes with no engine/credentials; only the
    # claim-derived request lookup is supplied. No database or native IO exists.
    jobs = object.__new__(ProviderChecks); ledger = object.__new__(QuotaLedger)
    jobs._target = ledger._target = SimpleNamespace(name='dev')
    expected = request()
    monkeypatch.setattr(jobs, 'execution_request', lambda _: expected)
    wrong = (replace(expected, identity=ProductIdentity('amazon-in', 'B012345678')) if change == 'asin'
             else replace(expected, context=replace(expected.context,
                 tracking=AmazonTrackingScope(TrackingMode.PIN_SPECIFIC, '110001'))))
    wire = ClairProviderHTTP()
    def forbidden(*args): pytest.fail('Mismatched request reached secret or quota preparation')
    monkeypatch.setattr(wire, '_prepare', forbidden)
    selected = claim(); bound = _ProviderBoundQuota(jobs, ledger, selected)
    with pytest.raises(TransportFailure):
        asyncio.run(wire._perform(wrong, ledger=bound, claim=selected))
