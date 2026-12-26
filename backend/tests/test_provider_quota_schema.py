"""Additive quota migration and unchanged pre-quota historical metadata."""
from io import StringIO
from alembic import command
from alembic.script import ScriptDirectory
from backend.app.database import migrations as m
from backend.app.database.old_tables.quota_rules import LEGACY_WINDOW_CHECKS,RESERVATION_CHECKS


def test_quota_revision_is_additive_seedless_and_restricts_application_grants():
    scripts=ScriptDirectory.from_config(m.alembic_config())
    assert scripts.get_heads()==['20261226_0037']
    revision=scripts.get_revision('20261020_0012')
    assert revision.down_revision=='20261020_0011'
    assert revision.module.WINDOW_CHECKS==LEGACY_WINDOW_CHECKS
    assert revision.module.RESERVATION_CHECKS==RESERVATION_CHECKS
    output=StringIO()
    command.upgrade(m.alembic_config(output_buffer=output),'20261020_0011:20261020_0012',sql=True)
    sql=output.getvalue()
    assert sql.count('CREATE TABLE ')==2 and 'DROP ' not in sql
    assert 'INSERT INTO ' not in sql and 'ALTER TABLE stocktracker.stock_check_attempts' not in sql
    updates=[line for line in sql.splitlines() if line.startswith('UPDATE ')]
    assert len(updates)==1 and updates[0].startswith('UPDATE stocktracker.alembic_version ')
    assert 'REVOKE INSERT,UPDATE,DELETE ON stocktracker.provider_quota_windows' in sql
    assert 'REVOKE UPDATE,DELETE ON stocktracker.provider_quota_reservations' in sql
    assert 'GRANT UPDATE (state,dispatched_at,settled_at)' in sql


def test_pre_quota_schemas_and_observation_streams_remain_frozen():
    for revision in m.REVISION_TABLES:
        if revision in {m.REVISION, '20261101_0026', '20261223_0027','20261224_0028','20261224_0029','20261224_0030','20261224_0031','20261224_0032','20261224_0033','20261224_0034','20261225_0035','20261225_0036', '20261027_0022','20261028_0024','20261029_0025','20261027_0023', '20261025_0021', '20261025_0020', '20261025_0019', '20261024_0018', '20261020_0012', '20261021_0013', '20261021_0014', '20261021_0015', '20261023_0016', '20261023_0017'}:continue
        old=m.metadata_for_revision(revision)
        assert not any('provider_quota' in name for name in old.tables)
    before=m.metadata_for_revision('20261020_0011')
    assert len(before.tables)==15 and len(m.metadata_for_revision(m.REVISION).tables)==41
    assert 'stream_id' in before.tables['stocktracker.stock_check_attempts'].c
    assert 'offer_condition' in before.tables['stocktracker.observation_streams'].c
    assert 'claim_digest' in before.tables['stocktracker.notification_outbox'].c


def test_no_automatic_entitlement_defaults():
    from backend.app.database.old_tables.quotas import ProviderQuotaWindow
    for name in ('cap','free_grant','verified_remaining','starts_at','ends_at','verified_at','verified_until',
                 'entitlement_verified','boundary_verified','paid_spend_blocked'):
        column=ProviderQuotaWindow.__table__.c[name]
        assert not column.nullable and column.default is None and column.server_default is None
