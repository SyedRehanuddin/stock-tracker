"""Deterministic fairness and trusted due-time policy, no catalog expansion."""
from datetime import UTC,datetime,timedelta
import pytest


def test_priority_rotates_users_and_eventually_serves_every_overdue_product():
    from backend.app.scheduler.policy import priority,next_due
    now=datetime(2026,10,17,tzinfo=UTC)
    # Synthetic planner only: 51 products for one user and one for 19 later users.
    rows=[{'user':u,'product':(u,p),'due':now,'turn':0} for u in range(20) for p in range(51 if u==0 else 1)]
    seen=set()
    for turn in range(1,1021):
        now+=timedelta(seconds=2) # all completed items may be due again: sustained load
        item=min(rows,key=lambda r:priority(r['turn'],r['due'],r['user'],r['product']))
        seen.add(item['product']);item['due']=next_due(now,1)
        for row in rows:
            if row['user']==item['user']:row['turn']=turn
        if turn==20:assert len({u for u,p in seen})==20
    assert len(seen)==70


@pytest.mark.parametrize('interval',[0,-1,True,1.5])
def test_invalid_interval_is_rejected(interval):
    from backend.app.scheduler.policy import next_due
    with pytest.raises(ValueError):next_due(datetime.now(UTC),interval)


def test_due_time_uses_completion_not_old_backlog_or_source_observation():
    from backend.app.scheduler.policy import next_due,backoff_seconds
    now=datetime(2026,10,17,tzinfo=UTC)
    assert next_due(now,900)==now+timedelta(seconds=900)
    assert [backoff_seconds(n) for n in range(1,9)]==[30,60,120,240,480,900,900,900]
    with pytest.raises(ValueError):next_due(now.replace(tzinfo=None),900)


def test_new_scheduler_schema_is_minimal_and_old_snapshots_frozen():
    from backend.app.database import migrations as m
    assert m.REVISION=='20261224_0030'
    for rev in ('20261017_0001','20261017_0002','20261017_0003','20261017_0004'):
        old=m.metadata_for_revision(rev)
        assert 'scheduler_turn' not in old.tables['stocktracker.users'].c
        assert 'scheduler_retry_at' not in old.tables['stocktracker.products'].c
    latest=m.metadata_for_revision(m.REVISION)
    assert len(m.metadata_for_revision('20261017_0007').tables)==10
    assert len(m.metadata_for_revision('20261017_0008').tables)==11
    assert len(latest.tables)==37
    assert latest.tables['stocktracker.users'].c.scheduler_turn.nullable is False
    assert latest.tables['stocktracker.products'].c.scheduler_retry_at.nullable


def test_revision_five_is_additive_and_keeps_historical_users_products_exact():
    from io import StringIO
    from alembic import command
    from alembic.script import ScriptDirectory
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy import create_mock_engine
    from backend.app.database import migrations as m
    emitted=[];buffer=StringIO();config=m.alembic_config(output_buffer=buffer)
    scripts=ScriptDirectory.from_config(config)
    engine=create_mock_engine('postgresql+psycopg://',lambda sql,*a,**kw:emitted.append(sql))
    with Operations.context(MigrationContext.configure(engine.connect())):scripts.get_revision('20261017_0001').module.upgrade()
    originals={x.element.name:x.element for x in emitted if x.__class__.__name__=='CreateTable'}
    for revision in ('20261017_0001','20261017_0002','20261017_0003','20261017_0004'):
        metadata=m.metadata_for_revision(revision)
        for name in ('users','products'):
            table=metadata.tables['stocktracker.'+name]
            assert set(table.c.keys())==set(originals[name].c.keys())
            assert {str(c.name) for c in table.constraints}=={str(c.name) for c in originals[name].constraints}
    command.upgrade(config,'20261017_0004:20261017_0005',sql=True)
    sql=buffer.getvalue()
    assert 'ADD COLUMN scheduler_turn BIGINT DEFAULT' in sql
    assert 'ADD COLUMN scheduler_retry_at TIMESTAMP WITH TIME ZONE' in sql
    assert 'CREATE TABLE' not in sql and 'DROP' not in sql
