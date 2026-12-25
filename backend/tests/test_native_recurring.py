"""Native pilot authority never inherits an offline or one-shot permission."""
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4
import pytest


def approval():
    from backend.app.real_checks.controlled_recurring import NativeRecurringApproval
    return NativeRecurringApproval(*(uuid4() for _ in range(6)),
        datetime.now(UTC)+timedelta(minutes=9), 2, 300)


def test_native_approval_is_distinct_from_the_offline_contract():
    from backend.app.real_checks.controlled_recurring import RecurringApproval, NativeRecurringApproval
    value=approval()
    assert type(value) is NativeRecurringApproval and type(value) is not RecurringApproval
    for change in [{'max_checks':4},{'max_checks':True},{'interval_seconds':89},
                   {'expires_at':datetime.now()},{'owner_id':'untrusted'}]:
        with pytest.raises(ValueError):replace(value,**change)


def test_native_coordinator_has_no_implicit_network_or_secret_initialization():
    from backend.app.real_checks.controlled_recurring import NativeRecurring
    with pytest.raises(ValueError):NativeRecurring(SimpleNamespace(name='foreign'),SimpleNamespace(name='dev'))


def test_grant_migration_retains_the_offline_historical_constraint():
    from backend.app.database import migrations as m
    from alembic import command
    from io import StringIO
    assert m.REVISION=='20261225_0036'
    for revision in ['20261027_0023','20261028_0024','20261029_0025']:
        table=m.metadata_for_revision(revision).tables['stocktracker.monitoring_grants']
        check=next(c for c in table.constraints if str(c.name).endswith('_offline_only'))
        assert 'NATIVE_HTTPS' not in str(check.sqltext)
    current=m.metadata_for_revision(m.REVISION)
    assert len(current.tables)==40 and sum(len(t.constraints) for t in current.tables.values())==300
    check=next(c for c in current.tables['stocktracker.monitoring_grants'].constraints if str(c.name).endswith('_offline_only'))
    assert 'NATIVE_HTTPS' in str(check.sqltext)
    output=StringIO();command.upgrade(m.alembic_config(output_buffer=output),'20261029_0025:20261101_0026',sql=True)
    sql=output.getvalue()
    assert 'CREATE TABLE' not in sql and 'INSERT INTO stocktracker.' not in sql
    assert all('UPDATE stocktracker.'+table+' ' not in sql for table in m.TABLES)
