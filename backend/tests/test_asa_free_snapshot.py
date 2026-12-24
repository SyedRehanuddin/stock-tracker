"""Free-credit snapshots are local single-use permission, not billing periods."""
from datetime import timedelta
from dataclasses import replace
from uuid import uuid4

import pytest
from backend.tests.test_amazon_adapters import NOW


def snapshot(**changes):
    from backend.app.quotas.asa_snapshot import ASAFreeCreditSnapshot
    return ASAFreeCreditSnapshot(**(dict(verified_at=NOW,expires_at=NOW+timedelta(minutes=5),
        free_grant=5000,available_credits=4990,evidence_id=uuid4(),free_plan_verified=True,
        free_credits_verified=True,paid_spend_blocked=True,exhaustion_rejects_verified=True,
        source_use_verified=True,exclusive_account_verified=True)|changes))


def test_snapshot_has_explicit_mode_five_credit_cap_and_only_local_times():
    row=snapshot().window_values()
    assert row['evidence_mode']=='ASA_FREE_SNAPSHOT' and row['provider_id']=='amazon-scraper-api'
    assert row['verified_remaining']==4990 and row['free_grant']==5000
    assert row['cap']==row['unit_cost']==5 and row['billing_unit']=='LEGACY_UNITS'
    assert row['starts_at']==row['verified_at']==NOW
    assert row['ends_at']==row['verified_until']==NOW+timedelta(minutes=5)


@pytest.mark.parametrize('changes',[
    {'available_credits':4},{'available_credits':None},{'available_credits':4990.0},
    {'available_credits':True},{'available_credits':5001},{'free_grant':5001},
    {'free_grant':5},{'expires_at':NOW},{'expires_at':NOW+timedelta(minutes=5,microseconds=1)},
    {'verified_at':NOW.replace(tzinfo=None)},
    *[{name:value} for name in ('free_plan_verified','free_credits_verified','paid_spend_blocked',
       'exhaustion_rejects_verified','source_use_verified','exclusive_account_verified') for value in (False,None,1)],
])
def test_insufficient_stale_or_incomplete_free_paid_source_evidence_is_rejected(changes):
    with pytest.raises(ValueError):snapshot(**changes)


def test_exact_last_five_available_credits_can_only_fund_one_standard_attempt():
    assert snapshot(available_credits=5).window_values()['cap']==5


def test_historical_0020_check_cannot_accept_the_new_snapshot_mode():
    from backend.app.database import migrations as m
    def expression(revision):
        table=m.metadata_for_revision(revision).tables['stocktracker.provider_quota_windows']
        return str(next(c.sqltext for c in table.constraints if str(c.name)=='ck_provider_quota_windows_evidence_mode'))
    assert 'ASA_FREE_SNAPSHOT' not in expression('20261025_0020')
    assert 'ASA_FREE_SNAPSHOT' in expression('20261025_0021')


def test_migration_replaces_only_the_exact_named_evidence_check():
    from io import StringIO
    from alembic import command
    from backend.app.database import migrations as m
    output=StringIO()
    command.upgrade(m.alembic_config(output_buffer=output),'20261025_0020:20261025_0021',sql=True)
    sql=output.getvalue()
    assert 'DROP CONSTRAINT ck_provider_quota_windows_evidence_mode;' in sql
    assert 'ck_provider_quota_windows_ck_' not in sql
    assert 'ASA_FREE_SNAPSHOT' in sql
    assert all(token not in sql for token in ['DROP TABLE','DROP COLUMN','CREATE TABLE','GRANT ',
        'UPDATE stocktracker.provider_quota_windows','UPDATE stocktracker.user_subscriptions'])


def test_clair_read_only_preflight_verifies_retained_revision20(monkeypatch):
    from contextlib import contextmanager
    from types import SimpleNamespace
    from tools import clair_first_request as helper
    class Session:
        def connection(self):return object()
        def scalar(self,*args):return 0
        def scalars(self,*args):return SimpleNamespace(all=lambda:[])
        def get(self,*args):return None
    @contextmanager
    def readonly(*args):yield Session()
    monkeypatch.setattr(helper,'readonly',readonly)
    monkeypatch.setattr(helper,'owned_tuple',lambda *args:SimpleNamespace(id=uuid4(),next_check_at=NOW))
    monkeypatch.setattr(helper.m,'migration_context',lambda c:SimpleNamespace(get_current_heads=lambda:('20261025_0020',)))
    seen=[]
    def verify(connection,*,revision):seen.append(revision)
    monkeypatch.setattr(helper.m,'verify_schema',verify)
    helper.preflight(None,SimpleNamespace(owner=uuid4(),subscription=uuid4(),stream=uuid4()))
    assert seen==['20261025_0020']


def test_unknown_paid_route_proof_stops_before_key_or_provisioning(monkeypatch):
    from tools import asa_first_request as helper
    monkeypatch.setattr(helper,'preflight',lambda *args:(None,None))
    def confirm(message,phrase):
        if phrase=='PAID ROUTES BLOCKED':raise helper.Stop('Paid routes not proven blocked')
    monkeypatch.setattr(helper,'confirm',confirm)
    monkeypatch.setattr(helper.getpass,'getpass',lambda *args:pytest.fail('Unknown paid routes accessed a key'))
    monkeypatch.setattr(helper,'provision_window',lambda *args:pytest.fail('Unknown paid routes provisioned quota'))
    with pytest.raises(helper.Stop,match='not proven'):helper.prepare(None,None,None)


@pytest.mark.parametrize('name,database',[('dev','stocktracker_v2'),('test','stocktracker_v2_test')])
def test_snapshot_preflight_requires_reviewed_schema_before_key_or_owner_queries(monkeypatch,name,database):
    from contextlib import contextmanager
    from types import SimpleNamespace
    from tools import asa_first_request as helper
    from backend.app.database import migrations as m
    @contextmanager
    def readonly(*args):yield SimpleNamespace(connection=lambda:object())
    monkeypatch.setattr(helper,'readonly',readonly)
    monkeypatch.setattr(m,'migration_context',lambda c:SimpleNamespace(get_current_heads=lambda:('20261025_0020',)))
    monkeypatch.setattr(helper,'owned',lambda *args:pytest.fail('Snapshot preflight skipped migration gate'))
    with pytest.raises(helper.Stop,match='0022'):
        helper.preflight(SimpleNamespace(name=name,database=database),SimpleNamespace(owner=uuid4(),subscription=uuid4(),stream=uuid4()))
