"""A new authorization must retain, never settle, the old uncertain ASA debit."""
from datetime import UTC, datetime, timedelta
from uuid import uuid4
from dataclasses import replace

import pytest


def policy(**changes):
    from backend.app.quotas import asa_snapshot
    cls = getattr(asa_snapshot, 'ASARetainedDebitSnapshot', None)
    assert cls is not None, 'Explicit retained-debit snapshot contract required'
    now = datetime(2026, 10, 27, tzinfo=UTC)
    return cls(**(dict(verified_at=now, expires_at=now+timedelta(minutes=5),
        free_grant=5000, available_credits=4985, evidence_id=uuid4(),
        free_plan_verified=True, free_credits_verified=True, paid_spend_blocked=True,
        exhaustion_rejects_verified=True, source_use_verified=True, exclusive_account_verified=True,
        retained_job_id=uuid4(), retained_debit_id=uuid4(), stopped_revision=uuid4()) | changes))


def test_fresh_snapshot_holds_old_five_credits_without_settling_them():
    value=policy(); stored=value.window_values()
    assert stored['cap']==stored['unit_cost']==5
    assert stored['verified_remaining']==4985
    assert stored['asa_retained_job_id']==value.retained_job_id
    assert stored['asa_retained_debit_id']==value.retained_debit_id
    assert stored['asa_stopped_revision']==value.stopped_revision


@pytest.mark.parametrize('change',[
    {'available_credits':9}, {'available_credits':5}, {'available_credits':True},
    {'paid_spend_blocked':False}, {'exclusive_account_verified':False},
    {'source_use_verified':False}, {'retained_job_id':'untrusted'},
    {'retained_debit_id':None}, {'stopped_revision':None},
])
def test_reject_unfunded_hold_or_unreviewed_evidence(change):
    with pytest.raises(ValueError):policy(**change)


def test_exact_ten_credits_funds_one_new_request_plus_retained_hold():
    assert policy(available_credits=10).window_values()['verified_remaining']==10


def test_local_permission_cannot_extend_past_five_minutes():
    p=policy()
    with pytest.raises(ValueError):replace(p,expires_at=p.verified_at+timedelta(minutes=5,microseconds=1))


def test_migration_retains_prior_schema_and_unresolved_index_for_normal_jobs():
    from io import StringIO
    from alembic import command
    from backend.app.database import migrations as m
    old=m.metadata_for_revision('20261025_0021')
    new=m.metadata_for_revision('20261027_0022')
    assert 'asa_successor_of' not in old.tables['stocktracker.real_check_jobs'].c
    assert 'asa_retained_debit_id' not in old.tables['stocktracker.provider_quota_windows'].c
    previous=next(i for i in old.tables['stocktracker.real_check_jobs'].indexes if i.name=='uq_real_check_jobs_unresolved')
    assert str(previous.dialect_options['postgresql']['where'])=="state IN ('READY','LEASED','INTENT','RECONCILE','VALIDATED_OFFLINE')"
    assert len(new.tables)==23 and sum(len(t.constraints) for t in new.tables.values())==228
    out=StringIO();command.upgrade(m.alembic_config(output_buffer=out),'20261025_0021:20261027_0022',sql=True)
    sql=out.getvalue()
    assert 'asa_successor_of IS NULL' in sql and 'asa_successor_of IS NOT NULL' in sql
    assert 'verified_remaining >= 10' in sql and 'RESTRICT' in sql
    business_sql='\n'.join(line for line in sql.splitlines() if not line.startswith('UPDATE stocktracker.alembic_version '))
    assert 'UPDATE stocktracker.' not in business_sql and 'DELETE FROM stocktracker.' not in business_sql


def test_lifecycle_only_revision_keeps_its_original_indexes():
    from backend.app.database import migrations as m
    table=m.metadata_for_revision('20261021_0013').tables['stocktracker.real_check_jobs']
    assert {i.name for i in table.indexes}=={'ix_real_check_jobs_state_expiry'}


def test_review_contract_cannot_mix_pre_dispatch_recovery_with_retained_debit():
    from backend.app.real_checks.asa_successor import ASARetainedDebitApproval
    p=policy()
    values=dict(owner_id=uuid4(),subscription_id=uuid4(),stream_id=uuid4(),request_id=uuid4(),window_id=uuid4(),
        approval_revision=uuid4(),evidence_id=uuid4(),expires_at=p.expires_at,retained_job_id=uuid4())
    with pytest.raises(ValueError):ASARetainedDebitApproval(**values,canceled_predecessor_id=uuid4())


@pytest.mark.parametrize('revision',['20261025_0021','20261027_0022'])
def test_current_private_server_refuses_old_schema_before_constructing_app(monkeypatch,revision):
    from contextlib import contextmanager
    from types import SimpleNamespace
    from sqlalchemy.engine import URL
    from backend.app.database.config import DatabaseSettings
    from backend.app.database import migrations as m,safety,session
    from backend.app import main
    from tools import day21_server
    settings=DatabaseSettings(URL.create('postgresql+psycopg',username='stocktracker_app',
        password='SYNTHETIC_ONLY',host='localhost',database='stocktracker_v2_test'))
    @contextmanager
    def connect():yield SimpleNamespace(exec_driver_sql=lambda *a:None)
    monkeypatch.setattr(m,'load_target',lambda *a,**k:SimpleNamespace(settings=settings))
    monkeypatch.setattr(session,'build_engine',lambda *a:SimpleNamespace(connect=connect,dispose=lambda:None))
    monkeypatch.setattr(safety,'assert_permissions',lambda *a:None)
    monkeypatch.setattr(m,'migration_context',lambda *a:SimpleNamespace(get_current_heads=lambda:(revision,)))
    monkeypatch.setattr(m,'verify_schema',lambda *a,**k:None)
    monkeypatch.setattr(main,'create_app',lambda **k:pytest.fail('Constructed new ORM app against old schema'))
    with pytest.raises(ValueError,match='20261225_0035'):
        day21_server.build_app('test','https://localhost:8444',asa_private=True)
