"""Native policy and dormant recurrence, entirely synthetic and deterministic."""
from dataclasses import replace
import pytest
from backend.tests.test_tracking_alert_policy import pair, target
from backend.app.events import tracking_policy as policy
from backend.app.observations.price_history import PrivateNativeOrigin


def native_pair():
    return [replace(value, scope=replace(value.scope, origin=PrivateNativeOrigin.NATIVE_HTTPS))
            for value in pair()]


def test_native_crossing_requires_explicit_native_policy():
    before, after = native_pair()
    assert policy.decide(before, after, target=target(), restock_enabled=True).value == 'NO_ALERT'
    assert policy.decide_native(before, after, target=target(), restock_enabled=True).value == 'TARGET_PRICE'


@pytest.mark.parametrize('gap', ['UNKNOWN', 'MISSING_PRICE', 'INVALID_EVIDENCE'])
def test_native_gaps_never_manufacture_a_crossing(gap):
    from backend.app.observations.price_history import GapReason
    before, after = native_pair()
    before = replace(before, point=replace(before.point, price=None, gap_reason=GapReason(gap)))
    assert policy.decide_native(before, after, target=target(), restock_enabled=True).value == 'ALREADY_MET'


def test_native_and_offline_are_not_comparable():
    before, after = native_pair()
    assert policy.decide_native(pair()[0], after, target=target(), restock_enabled=True).value == 'ALREADY_MET'
    assert policy.decide_native(before, pair()[1], target=target(), restock_enabled=True).value == 'NO_ALERT'


@pytest.mark.parametrize('change', ['provider', 'baseline', 'sequence', 'receipt'])
def test_native_comparison_changes_break_target_continuity(change):
    before, after = native_pair()
    if change == 'provider': before = replace(before, scope=replace(before.scope, provider_id='amazon-scraper-api'))
    elif change == 'baseline': before = replace(before, scope=replace(before.scope, baseline_version='other-baseline'))
    elif change == 'sequence': after = replace(after, point=replace(after.point, sequence=3))
    else: before = replace(before, point=replace(before.point, observed_at=None))
    assert policy.decide_native(before, after, target=target(), restock_enabled=True).value == 'ALREADY_MET'


def test_recurring_fixture_coordinator_rejects_development_target_before_connecting():
    from types import SimpleNamespace
    from backend.app.real_checks.clair_cycles import OfflineClairCycles
    with pytest.raises(ValueError, match='test'):
        OfflineClairCycles(SimpleNamespace(name='dev'))


def test_historical_alert_delivery_prohibition_is_preserved():
    from backend.app.database import migrations as m
    for revision in m.REVISION_TABLES:
        table = m.metadata_for_revision(revision).tables.get('stocktracker.tracking_alert_decisions')
        if table is None: continue
        constraint = next(c for c in table.constraints if str(c.name).endswith('_offline_only'))
        assert 'NOT delivery_allowed' in str(constraint.sqltext)
        assert ('NATIVE_HTTPS' in str(constraint.sqltext)) == (revision in {'20261025_0019','20261025_0020','20261025_0021','20261027_0022','20261028_0024','20261029_0025','20261027_0023','20261101_0026', '20261223_0027','20261224_0028','20261224_0029','20261224_0030','20261224_0031','20261224_0032','20261224_0033','20261224_0034','20261225_0035',m.REVISION})


def test_private_react_entry_is_explicit_and_local_only(tmp_path, monkeypatch):
    import secrets
    from fastapi.testclient import TestClient
    from backend.app.main import create_app
    from backend.app.browser.config import BrowserSettings
    from backend.app.real_checks import private_ui
    origin = 'https://localhost:8443'
    (tmp_path / 'clair-private.html').write_text('<html>Private screen</html>', encoding='utf-8')
    monkeypatch.setattr(private_ui, 'DIST', tmp_path)
    with TestClient(create_app(), base_url=origin) as public:
        assert public.get('/clair-private/').status_code == 404
    with pytest.raises(ValueError): create_app(clair_private_ui=True)
    app = create_app(tracking_preview=True, clair_private=True, clair_private_ui=True,
        browser_settings=BrowserSettings(origin, secrets.token_bytes(64)))
    with TestClient(app, base_url=origin, client=('127.0.0.1', 50000)) as client:
        response = client.get('/clair-private/')
        assert response.status_code == 200 and response.headers['cache-control'] == 'no-store'
        assert response.headers['referrer-policy'] == 'same-origin'
        assert client.get('/clair-private/', headers={'Sec-Fetch-Site': 'none', 'Sec-Fetch-Mode': 'navigate', 'Sec-Fetch-Dest': 'document'}).status_code == 200
        assert client.get('/clair-private/', headers={'Sec-Fetch-Site': 'cross-site'}).status_code == 404
        assert "connect-src 'self'" in response.headers['content-security-policy']
        assert client.get('/clair-private/', headers={'Origin': 'https://evil.invalid'}).status_code in {403,404}
        assert client.get('/clair-private/', headers={'Host': 'evil.invalid'}).status_code in {403,404}
        assert client.get('/clair-private/assets/private.key').status_code == 404
    with TestClient(app, base_url=origin, client=('192.0.2.1', 50000)) as remote:
        assert remote.get('/clair-private/').status_code == 404
    with TestClient(app, base_url='http://localhost:8443', client=('127.0.0.1', 50000)) as insecure:
        assert insecure.get('/clair-private/').status_code == 404


def test_native_migration_extends_only_provenance_not_delivery_or_funding():
    from io import StringIO
    from alembic import command
    from backend.app.database import migrations as m
    output = StringIO()
    command.upgrade(m.alembic_config(output_buffer=output), '20261024_0018:20261025_0019', sql=True)
    sql = output.getvalue()
    assert "origin IN ('OFFLINE_FIXTURE','NATIVE_HTTPS') AND NOT delivery_allowed" in sql
    assert 'CREATE TABLE' not in sql and 'DROP TABLE' not in sql and 'INSERT INTO' not in sql
    assert 'GRANT' not in sql and 'provider_quota' not in sql
