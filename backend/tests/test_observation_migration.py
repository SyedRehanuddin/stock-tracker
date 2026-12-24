"""Minimal additive attempt storage and exact pre-Day8 schema snapshots."""
from io import StringIO
from alembic import command
from alembic.script import ScriptDirectory
from sqlalchemy import create_mock_engine
from alembic.migration import MigrationContext
from alembic.operations import Operations


def test_attempt_has_nullable_sequence_exact_price_and_unique_sequence_index():
    from backend.app.database.models import StockCheckAttempt
    table=StockCheckAttempt.__table__
    for name in ('mock_sequence','price_amount','price_currency'):assert table.c[name].nullable
    assert table.c.price_amount.type.scale is None
    index=next(i for i in table.indexes if i.name=='uq_stock_check_attempts_product_sequence')
    assert index.unique


def test_historical_attempt_snapshots_match_frozen_initial_migration():
    from backend.app.database import migrations as m
    scripts=ScriptDirectory.from_config(m.alembic_config());emitted=[]
    engine=create_mock_engine('postgresql+psycopg://',lambda sql,*a,**kw:emitted.append(sql))
    with Operations.context(MigrationContext.configure(engine.connect())):scripts.get_revision('20261017_0001').module.upgrade()
    original=next(x.element for x in emitted if x.__class__.__name__=='CreateTable' and x.element.name=='stock_check_attempts')
    for revision in ('20261017_0001','20261017_0002','20261017_0003'):
        table=m.metadata_for_revision(revision).tables['stocktracker.stock_check_attempts']
        assert set(table.c.keys())==set(original.c.keys())
        assert {str(c.name) for c in table.constraints}=={str(c.name) for c in original.constraints}
    assert 'mock_sequence' in m.metadata_for_revision('20261017_0004').tables['stocktracker.stock_check_attempts'].c


def test_revision_four_adds_only_attempt_columns_checks_and_index():
    from backend.app.database import migrations as m
    buffer=StringIO();config=m.alembic_config(output_buffer=buffer)
    scripts=ScriptDirectory.from_config(config)
    assert scripts.get_heads()==['20261224_0030'] and scripts.get_revision('20261017_0004').down_revision=='20261017_0003'
    command.upgrade(config,'20261017_0003:20261017_0004',sql=True)
    sql=buffer.getvalue()
    assert 'ADD COLUMN mock_sequence BIGINT' in sql and 'price_amount NUMERIC' in sql
    assert 'CREATE UNIQUE INDEX uq_stock_check_attempts_product_sequence' in sql
    assert 'CREATE TABLE' not in sql and 'DROP' not in sql
