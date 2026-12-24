"""Ledger schema/cursors and authenticated-only read contract."""
from io import StringIO
from uuid import uuid4
import pytest
from fastapi.testclient import TestClient


def test_event_ledger_has_same_product_foreign_keys_and_unique_trigger():
    from backend.app.database.models import StockEvent,StockCheckAttempt
    from sqlalchemy import UniqueConstraint
    table=StockEvent.__table__
    assert len(table.foreign_key_constraints)==3
    assert all(c.ondelete=='RESTRICT' for c in table.foreign_key_constraints)
    assert any(isinstance(c,UniqueConstraint) and list(c.columns.keys())==['triggering_observation_id'] for c in table.constraints)
    assert 'uq_stock_check_attempts_event_reference' in {str(c.name) for c in StockCheckAttempt.__table__.constraints}
    assert set(table.c.keys())=={'id','product_id','event_type','triggering_observation_id','previous_observation_id','triggering_sequence','previous_sequence','simulated','created_at'}


def test_revision_six_preserves_all_five_historical_shapes_and_adds_ledger():
    from backend.app.database import migrations as m
    from alembic import command
    from alembic.script import ScriptDirectory
    assert m.REVISION=='20261224_0030'
    for revision in ('20261017_0001','20261017_0002','20261017_0003','20261017_0004','20261017_0005'):
        metadata=m.metadata_for_revision(revision)
        assert 'stocktracker.stock_events' not in metadata.tables
        assert 'uq_stock_check_attempts_event_reference' not in {str(c.name) for c in metadata.tables['stocktracker.stock_check_attempts'].constraints}
    assert 'scheduler_turn' in m.metadata_for_revision('20261017_0005').tables['stocktracker.users'].c
    assert 'scheduler_turn' not in m.metadata_for_revision('20261017_0004').tables['stocktracker.users'].c
    buffer=StringIO();config=m.alembic_config(output_buffer=buffer)
    scripts=ScriptDirectory.from_config(config)
    assert scripts.get_revision('20261017_0006').down_revision=='20261017_0005'
    command.upgrade(config,'20261017_0005:20261017_0006',sql=True)
    sql=buffer.getvalue()
    assert 'CREATE TABLE stocktracker.stock_events' in sql and 'DROP' not in sql


@pytest.mark.parametrize('header',[None,'Bearer bad','Basic fictional'])
def test_event_history_requires_authentication(header):
    from backend.app.main import create_app
    with TestClient(create_app()) as client:
        response=client.get('/api/watchlist/'+str(uuid4())+'/events',headers={} if header is None else {'Authorization':header})
        assert response.status_code==401 and response.headers['cache-control']=='no-store'


def test_event_cursor_is_distinct_bounded_and_product_scoped():
    from backend.app.events.cursor import EventCursor,encode_cursor,decode_cursor,CursorError
    from backend.app.observations.cursor import Cursor,encode_cursor as observation_cursor
    from datetime import UTC,datetime
    value=EventCursor(product_id=uuid4(),sequence=3,event_id=uuid4())
    assert decode_cursor(encode_cursor(value))==value
    for raw in ('bad','a'*513,observation_cursor(Cursor(product_id=value.product_id,sequence=3,started_at=datetime.now(UTC),attempt_id=value.event_id))):
        with pytest.raises(CursorError):decode_cursor(raw)
