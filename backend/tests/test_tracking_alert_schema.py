"""Offline additive migration and frozen historical metadata checks."""
from io import StringIO

from alembic import command
from alembic.script import ScriptDirectory

from backend.app.database import migrations as m


def test_alert_foundation_is_additive_after_the_actual_committed_head():
    scripts = ScriptDirectory.from_config(m.alembic_config())
    assert scripts.get_heads() == ['20261226_0037']
    assert scripts.get_revision('20261021_0015').down_revision == '20261021_0014'
    output = StringIO()
    command.upgrade(m.alembic_config(output_buffer=output), '20261021_0014:20261021_0015', sql=True)
    sql = output.getvalue()
    for table in ('tracking_alert_preferences', 'tracking_alert_decisions'):
        assert 'CREATE TABLE stocktracker.' + table in sql
    assert 'ADD COLUMN alert_preference_revision UUID' in sql
    assert 'GRANT UPDATE (subscription_id)' in sql
    assert 'REVOKE UPDATE, DELETE' in sql
    assert 'DROP TABLE' not in sql and 'DROP CONSTRAINT' not in sql
    assert 'INSERT INTO stocktracker.tracking_alert' not in sql
    assert 'notification_outbox' not in sql and 'stock_events' not in sql
    assert "origin VARCHAR(20) DEFAULT 'OFFLINE_FIXTURE' NOT NULL" in sql


def test_previous_head_preserves_the_exact_pre_alert_schema():
    old = m.metadata_for_revision('20261021_0014')
    current = m.metadata_for_revision(m.REVISION)
    assert len(old.tables) == 19 and len(current.tables) ==41
    assert sum(len(table.constraints) for table in old.tables.values()) == 184
    assert 'alert_preference_revision' not in old.tables['stocktracker.real_check_beneficiaries'].c
    assert 'alert_preference_revision' in current.tables['stocktracker.real_check_beneficiaries'].c
    assert {str(c.name) for c in old.tables['stocktracker.stock_events'].constraints} == {
        str(c.name) for c in current.tables['stocktracker.stock_events'].constraints}


def test_every_frozen_revision_remains_reconstructible_without_alert_tables():
    for revision in m.REVISION_TABLES:
        metadata = m.metadata_for_revision(revision)
        if revision not in {m.REVISION, '20261101_0026', '20261223_0027','20261224_0028','20261224_0029','20261224_0030','20261224_0031','20261224_0032','20261224_0033','20261224_0034','20261225_0035','20261225_0036', '20261027_0022','20261028_0024','20261029_0025','20261027_0023', '20261025_0021', '20261025_0020', '20261025_0019', '20261024_0018', '20261021_0015', '20261023_0016', '20261023_0017'}:
            assert not any('tracking_alert_' in name for name in metadata.tables)
        list(metadata.sorted_tables)
