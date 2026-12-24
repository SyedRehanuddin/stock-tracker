"""Offline R2 migration inventory and frozen pre-tracking compatibility."""
from io import StringIO

from alembic import command
from alembic.script import ScriptDirectory
from sqlalchemy import CheckConstraint

from backend.app.database import migrations as m, models


def test_tracking_revision_is_additive_and_keeps_previous_head_frozen():
    scripts = ScriptDirectory.from_config(m.alembic_config())
    assert scripts.get_heads() == ['20261224_0032']
    assert scripts.get_revision('20261020_0011').down_revision == '20261017_0010'
    from backend.app.database.tracking_schema import STREAM_CHECKS, ATTEMPT_CHECKS
    frozen = scripts.get_revision('20261020_0011').module
    assert frozen.STREAM_CHECKS == STREAM_CHECKS
    assert frozen.ATTEMPT_CHECKS == ATTEMPT_CHECKS
    output = StringIO()
    command.upgrade(m.alembic_config(output_buffer=output), '20261017_0010:20261020_0011', sql=True)
    sql = output.getvalue()
    assert 'CREATE TABLE stocktracker.observation_streams' in sql
    assert 'ADD COLUMN stream_id UUID' in sql
    assert 'DROP ' not in sql
    updates = [line for line in sql.splitlines() if line.startswith('UPDATE ')]
    assert len(updates) == 1 and updates[0].startswith('UPDATE stocktracker.alembic_version SET ')
    assert 'REVOKE UPDATE ON stocktracker.observation_streams' in sql
    assert 'stock_events' not in sql and 'notification_outbox' not in sql


def test_all_previous_revisions_keep_original_product_and_attempt_columns():
    for number in range(1, 11):
        old = m.metadata_for_revision(f'20261017_{number:04}')
        assert 'stocktracker.observation_streams' not in old.tables
        attempts = old.tables['stocktracker.stock_check_attempts']
        assert 'stream_id' not in attempts.c and 'image_url' not in attempts.c
        assert 'uq_products_tracking_reference' not in {
            str(item.name) for item in old.tables['stocktracker.products'].constraints}
    before = m.metadata_for_revision('20261017_0010')
    assert len(before.tables) == 14
    assert len(m.metadata_for_revision(m.REVISION).tables) ==39
    assert 'email_verified_at' in before.tables['stocktracker.users'].c
    assert 'claim_digest' in before.tables['stocktracker.notification_outbox'].c


def test_mock_event_constraints_and_original_product_uniqueness_remain_exact():
    assert models.StockEvent.__table__.c.simulated.nullable is False
    checks = {item.name: str(item.sqltext) for item in models.StockEvent.__table__.constraints
              if isinstance(item, CheckConstraint)}
    assert checks['ck_stock_events_simulated'] == 'simulated'
    assert checks['ck_stock_events_adjacent'] == 'previous_sequence > 0 AND triggering_sequence = previous_sequence + 1'
    unique = next(item for item in models.Product.__table__.constraints
                  if item.name == 'uq_products_identity_context')
    assert list(unique.columns.keys()) == ['namespace', 'external_id', 'seller_id', 'delivery_region', 'condition']


def test_tracking_fields_are_nullable_and_have_no_legacy_backfill_defaults():
    for name in ('stream_id', 'stream_sequence', 'tracking_context', 'verified_pin',
                 'source_product_name', 'image_url', 'reference_price_amount',
                 'reference_price_currency', 'reference_price_kind', 'customer_rating', 'ratings_count'):
        column = models.StockCheckAttempt.__table__.c[name]
        assert column.nullable and column.server_default is None
