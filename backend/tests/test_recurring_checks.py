"""Offline recurring-adapter and frozen schema contracts."""
from io import StringIO
from uuid import uuid4

from alembic import command
from alembic.script import ScriptDirectory

from backend.app.database import migrations as m
from backend.app.providers import Availability
from backend.tests.test_amazon_adapters import IDENTITY, QuotaDouble, setup


def test_claimed_request_can_resume_only_reserved_receipt_with_fresh_dispatch_permission():
    adapter, ledger, transport, context = setup(ledger=QuotaDouble(bad_receipt={'replayed': True}))
    result = adapter.check_claimed(IDENTITY, context, request_id=uuid4())
    assert result.availability == Availability.AVAILABLE
    assert ledger.row.state == 'CHARGED'


def test_claimed_request_still_cannot_execute_without_exact_true_dispatch_permission():
    adapter, ledger, transport, context = setup(ledger=QuotaDouble(permit=False, bad_receipt={'replayed': True}))
    result = adapter.check_claimed(IDENTITY, context, request_id=uuid4())
    assert result.availability == Availability.UNKNOWN
    assert transport.exchange(None).status == 200


def test_recurring_schema_preserves_frozen_thirteen_and_legacy_nullable_observations():
    assert ScriptDirectory.from_config(m.alembic_config()).get_heads() == ['20261224_0033']
    old = m.metadata_for_revision('20261021_0013')
    assert len(old.tables) == 18
    assert 'real_job_id' not in old.tables['stocktracker.stock_check_attempts'].c
    job = old.tables['stocktracker.real_check_jobs']
    assert 'cycle_number' not in job.c and 'kind' not in job.c
    unique = next(c for c in job.constraints if str(c.name) == 'uq_real_check_jobs_stream')
    assert list(unique.columns.keys()) == ['stream_id']
    from backend.app.database.models import StockCheckAttempt
    assert StockCheckAttempt.__table__.c.real_job_id.nullable
    assert StockCheckAttempt.__table__.c.real_job_id.server_default is None
    output = StringIO()
    command.upgrade(m.alembic_config(output_buffer=output), '20261021_0013:20261021_0014', sql=True)
    sql = output.getvalue()
    assert 'CREATE TABLE stocktracker.real_check_beneficiaries' in sql
    assert 'INSERT INTO ' not in sql
    assert 'REVOKE UPDATE,DELETE ON stocktracker.real_check_beneficiaries' in sql
