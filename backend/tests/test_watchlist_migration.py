"""Frozen old subscription schema and additive personal-label revision."""
from io import StringIO
from alembic import command
from alembic.script import ScriptDirectory
from sqlalchemy import create_mock_engine
from alembic.migration import MigrationContext
from alembic.operations import Operations


def test_current_subscription_has_nullable_personal_label_constraint():
    from backend.app.database.models import UserSubscription,Product
    assert UserSubscription.__table__.c.label.nullable
    assert UserSubscription.__table__.c.label.type.length==120
    assert 'label' not in Product.__table__.c
    assert 'ck_user_subscriptions_label' in {str(c.name) for c in UserSubscription.__table__.constraints}


def test_old_revision_snapshots_do_not_inherit_new_label():
    from backend.app.database import migrations as m
    for revision in ('20261017_0001','20261017_0002'):
        table=m.metadata_for_revision(revision).tables['stocktracker.user_subscriptions']
        assert 'label' not in table.c
        assert 'ck_user_subscriptions_label' not in {str(c.name) for c in table.constraints}
    assert 'label' in m.metadata_for_revision('20261017_0003').tables['stocktracker.user_subscriptions'].c


def test_old_subscription_expectation_matches_original_frozen_migration():
    from backend.app.database import migrations as m
    scripts=ScriptDirectory.from_config(m.alembic_config())
    emitted=[]
    engine=create_mock_engine('postgresql+psycopg://',lambda sql,*a,**kw:emitted.append(sql))
    with Operations.context(MigrationContext.configure(engine.connect())):
        scripts.get_revision('20261017_0001').module.upgrade()
    original=next(item.element for item in emitted if item.__class__.__name__=='CreateTable' and item.element.name=='user_subscriptions')
    for revision in ('20261017_0001','20261017_0002'):
        expected=m.metadata_for_revision(revision).tables['stocktracker.user_subscriptions']
        assert set(expected.c.keys())==set(original.c.keys())
        assert {str(c.name) for c in expected.constraints}=={str(c.name) for c in original.constraints}
        for name in original.c.keys():
            assert expected.c[name].nullable==original.c[name].nullable
            assert str(expected.c[name].type)==str(original.c[name].type)
            if original.c[name].server_default is None:
                assert expected.c[name].server_default is None
            else:
                assert str(expected.c[name].server_default.arg)==str(original.c[name].server_default.arg)


def test_new_revision_is_additive_and_revises_day6_without_rewriting():
    from backend.app.database import migrations as m
    config=m.alembic_config(output_buffer=StringIO())
    scripts=ScriptDirectory.from_config(config)
    assert scripts.get_heads()==['20261225_0036']
    assert scripts.get_revision('20261017_0003').down_revision=='20261017_0002'
    command.upgrade(config,'20261017_0002:20261017_0003',sql=True)
    sql=config.output_buffer.getvalue()
    assert 'ADD COLUMN label VARCHAR(120)' in sql and 'ck_user_subscriptions_label' in sql
    assert 'DROP' not in sql and 'CREATE TABLE' not in sql
