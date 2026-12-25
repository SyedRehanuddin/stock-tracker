"""Offline lifecycle contracts and additive migration; no provider execution."""
from datetime import UTC, datetime
from io import StringIO
from uuid import uuid4

import pytest
from alembic import command
from alembic.script import ScriptDirectory

from backend.app.database import migrations as m


def test_fenced_claim_requires_bounded_typed_identity_and_hides_token():
    from backend.app.real_checks.domain import Claim
    values = dict(job_id=uuid4(), stream_id=uuid4(), request_id=uuid4(), generation=1,
                  token='x' * 43, expires_at=datetime(2026, 10, 22, tzinfo=UTC))
    claim = Claim(**values)
    assert claim.token not in repr(claim)
    for changes in ({'generation': 0}, {'generation': True}, {'generation': 2**63},
                    {'token': ''}, {'job_id': 'untrusted'},
                    {'expires_at': datetime(2026, 10, 22)}):
        with pytest.raises(ValueError):
            Claim(**(values | changes))


def test_jobs_revision_is_additive_seedless_and_preserves_old_metadata():
    scripts = ScriptDirectory.from_config(m.alembic_config())
    assert scripts.get_heads() == ['20261225_0036']
    revision = scripts.get_revision('20261021_0013')
    assert revision.down_revision == '20261020_0012'
    output = StringIO()
    command.upgrade(m.alembic_config(output_buffer=output), '20261020_0012:20261021_0013', sql=True)
    sql = output.getvalue()
    assert sql.count('CREATE TABLE ') == 1
    assert 'CREATE TABLE stocktracker.real_check_jobs' in sql
    assert 'DROP ' not in sql and 'INSERT INTO ' not in sql
    assert 'REVOKE UPDATE,DELETE ON stocktracker.real_check_jobs' in sql
    assert 'stock_check_attempts' not in sql and 'provider_quota' not in sql
    assert 'ADD COLUMN real_check_turn' in sql
    for old_revision in m.REVISION_TABLES:
        old = m.metadata_for_revision(old_revision)
        if old_revision not in {m.REVISION, '20261101_0026', '20261223_0027','20261224_0028','20261224_0029','20261224_0030','20261224_0031','20261224_0032','20261224_0033','20261224_0034','20261225_0035', '20261027_0022','20261028_0024','20261029_0025','20261027_0023', '20261025_0021', '20261025_0020', '20261025_0019', '20261024_0018', '20261021_0013', '20261021_0014', '20261021_0015', '20261023_0016', '20261023_0017'}:
            assert 'stocktracker.real_check_jobs' not in old.tables
            assert 'real_check_turn' not in old.tables['stocktracker.users'].c
    assert len(m.metadata_for_revision('20261020_0012').tables) == 17
    assert len(m.metadata_for_revision(m.REVISION).tables) ==40


def test_job_lifecycle_is_not_a_network_or_observation_executor():
    from backend.app.real_checks.service import RealCheckJobs
    assert not hasattr(RealCheckJobs, 'dispatch')
    assert not hasattr(RealCheckJobs, 'execute')
    assert not hasattr(RealCheckJobs, 'save_observation')
