"""Finite offline grants are distinct from preferences, funding and native consent."""
from datetime import UTC,datetime,timedelta
from dataclasses import replace
from types import SimpleNamespace
from uuid import uuid4
import pytest
from backend.app.real_checks.controlled_recurring import RecurringApproval,OfflineRecurring


def approval():
    now=datetime(2026,1,1,tzinfo=UTC)
    return RecurringApproval(uuid4(),uuid4(),uuid4(),uuid4(),uuid4(),uuid4(),now+timedelta(minutes=5),2,90)


@pytest.mark.parametrize('change',[{'max_checks':0},{'max_checks':4},{'max_checks':True},
    {'interval_seconds':89},{'interval_seconds':301},{'interval_seconds':True},
    {'expires_at':datetime(2026,1,1)},{'owner_id':'invalid'}])
def test_strict_bounded_operator_plan(change):
    with pytest.raises(ValueError):replace(approval(),**change)


def test_coordinator_rejects_development_before_reading_settings_or_connecting():
    with pytest.raises(ValueError,match='test'):
        OfflineRecurring(SimpleNamespace(name='dev'),SimpleNamespace(name='dev'))


def test_operator_and_application_must_share_the_exact_test_instance():
    from sqlalchemy.engine import URL
    from backend.app.database.safety import Target
    from backend.app.database.config import DatabaseSettings
    def target(purpose,port):
        role='stocktracker_app' if purpose=='application' else 'stocktracker_migrator'
        settings=DatabaseSettings(URL.create('postgresql+psycopg',username=role,password='SYNTHETIC_ONLY',host='localhost',port=port,database='stocktracker_v2_test'))
        return Target(settings,'stocktracker_v2_test',role,'test',purpose)
    with pytest.raises(ValueError,match='instances'):
        OfflineRecurring(target('application',5432),target('migration',5433))


def test_additive_offline_plan_schema_preserves_all_twenty_two_old_revisions():
    from backend.app.database import migrations as m
    from alembic import command
    from io import StringIO
    old=m.metadata_for_revision('20261027_0022');new=m.metadata_for_revision('20261027_0023')
    assert len(old.tables)==23 and sum(len(t.constraints) for t in old.tables.values())==228
    assert len(new.tables)==25 and sum(len(t.constraints) for t in new.tables.values())==243
    out=StringIO();command.upgrade(m.alembic_config(output_buffer=out),'20261027_0022:20261027_0023',sql=True)
    sql=out.getvalue();assert sql.count('CREATE TABLE ')==2 and 'DROP ' not in sql and 'INSERT INTO ' not in sql
    assert 'GRANT UPDATE (consented_at,revoked_at)' in sql
    assert 'UPDATE stocktracker.user_subscriptions' not in sql
