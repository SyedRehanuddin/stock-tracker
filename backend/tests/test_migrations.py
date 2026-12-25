"""Migration target guards, offline SQL and safe errors; no PostgreSQL needed."""
from io import StringIO
from pathlib import Path
import traceback

from alembic import command
from alembic.script import ScriptDirectory
import pytest
from sqlalchemy import create_mock_engine

from backend.app.database import migrations as m

DEV='postgresql+psycopg://stocktracker_migrator:FICTIONAL_ONLY@127.0.0.1:5432/stocktracker_v2'
TEST=DEV.replace('/stocktracker_v2','/stocktracker_v2_test')


def test_missing_named_setting_never_falls_back_to_application_url():
    with pytest.raises(m.MigrationSafetyError):
        m.load_target('dev','migration',environ={'DATABASE_URL':DEV})


@pytest.mark.parametrize('url',[DEV.replace('stocktracker_migrator','stocktracker_app'),
    DEV.replace('stocktracker_v2','unrelated'),DEV.replace('127.0.0.1','example.invalid'),
    DEV.replace('stocktracker_migrator','postgres'),TEST,'not a URL',''])
def test_development_migration_rejects_wrong_role_host_or_database(url):
    with pytest.raises(m.MigrationSafetyError) as caught:
        m.load_target('dev','migration',environ={'MIGRATION_DATABASE_URL':url})
    assert 'FICTIONAL_ONLY' not in ''.join(traceback.format_exception(caught.value))


@pytest.mark.parametrize('key,url,purpose',[
    ('TEST_DATABASE_URL',DEV,'application'),
    ('TEST_MIGRATION_DATABASE_URL',DEV,'migration'),
    ('TEST_DATABASE_URL',TEST,'application'),
    ('TEST_MIGRATION_DATABASE_URL',TEST.replace('stocktracker_migrator','stocktracker_app'),'migration'),
])
def test_test_settings_reject_development_or_wrong_identity(key,url,purpose):
    with pytest.raises(m.MigrationSafetyError):m.load_target('test',purpose,environ={key:url})


def test_explicit_test_connections_remain_distinct_and_private():
    migration=m.load_target('test','migration',environ={'TEST_MIGRATION_DATABASE_URL':TEST})
    application=m.load_target('test','application',environ={'TEST_DATABASE_URL':TEST.replace('stocktracker_migrator','stocktracker_app')})
    assert migration.database==application.database=='stocktracker_v2_test'
    assert migration.role=='stocktracker_migrator' and application.role=='stocktracker_app'
    assert 'FICTIONAL_ONLY' not in repr(migration)


def test_explicit_dotenv_configuration_is_not_searched_or_interpolated(tmp_path,monkeypatch):
    path=tmp_path/'fixture.env'
    path.write_text('MIGRATION_DATABASE_URL='+DEV.replace('FICTIONAL_ONLY','${UNEXPANDED}'),encoding='utf-8')
    monkeypatch.setenv('UNEXPANDED','MUST_NOT_EXPAND')
    target=m.load_target('dev','migration',environ={},env_file=path)
    assert target.settings.url.password=='${UNEXPANDED}'
    with pytest.raises(m.MigrationSafetyError):
        m.load_target('dev','migration',environ={'MIGRATION_DATABASE_URL':''},env_file=path)


def test_invalid_target_names_fail_before_connections():
    for target,purpose in [('production','migration'),('dev','application'),('test','admin')]:
        with pytest.raises(m.MigrationSafetyError):m.load_target(target,purpose,environ={})


def test_authenticated_identity_must_match_before_any_other_operation():
    target=m.load_target('test','application',environ={'TEST_DATABASE_URL':TEST.replace('stocktracker_migrator','stocktracker_app')})
    class Result:
        def mappings(self):return self
        def one(self):return {'database':'stocktracker_v2','role':'stocktracker_app','session_role':'stocktracker_app'}
    class Connection:
        def execute(self,statement):return Result()
    with pytest.raises(m.MigrationSafetyError):m.assert_identity(Connection(),target)


def test_initial_revision_is_discoverable_and_offline_sql_has_all_six_tables():
    buffer=StringIO()
    config=m.alembic_config(output_buffer=buffer)
    scripts=ScriptDirectory.from_config(config)
    assert scripts.get_heads()==['20261225_0035']
    command.upgrade(config,'head',sql=True)
    sql=buffer.getvalue()
    for table in ('users','products','user_subscriptions','stock_check_attempts','notification_outbox','user_settings','alembic_version'):
        assert 'CREATE TABLE stocktracker.'+table in sql
    assert 'UNIQUE NULLS NOT DISTINCT' in sql
    assert 'ON DELETE RESTRICT' in sql
    assert 'TIMESTAMP WITH TIME ZONE' in sql
    assert 'retryable BOOLEAN DEFAULT false' in sql
    assert 'notifications_enabled BOOLEAN DEFAULT true' in sql
    assert 'REVOKE' in sql and 'alembic_version' in sql
    assert 'FOREIGN KEY(product_id, simulated)' in sql
    assert 'availability' in sql and 'UNKNOWN' in sql
    assert 'delivered_at IS NOT NULL' in sql
    assert 'postgresql+psycopg://' not in sql


def test_offline_revision_matches_current_declarative_table_and_constraint_inventory():
    from backend.app.database.models import Base
    config=m.alembic_config()
    scripts=ScriptDirectory.from_config(config)
    # Execute actual frozen Alembic operations against a DDL-recording PostgreSQL
    # engine, rather than matching source text or using create_all.
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    emitted=[]
    engine=create_mock_engine('postgresql+psycopg://',lambda sql,*a,**kw:emitted.append(sql))
    revisions=list(reversed(list(scripts.walk_revisions())))
    context=MigrationContext.configure(engine.connect())
    with Operations.context(context):
        for revision in revisions:revision.module.upgrade()
    created={item.element.name:item.element for item in emitted if hasattr(item,'element') and item.__class__.__name__=='CreateTable'}
    assert set(created)=={t.name for t in Base.metadata.tables.values()}
    for table in Base.metadata.tables.values():
        actual=created[table.name]
        added_columns={item.column.name for item in emitted if item.__class__.__name__=='AddColumn' and item.table_name==table.name}
        added_constraints={str(item.element.name) for item in emitted if item.__class__.__name__=='AddConstraint' and item.element.table.name==table.name}
        assert set(actual.c.keys())|added_columns==set(table.c.keys())
        assert {str(c.name) for c in actual.constraints}|added_constraints=={str(c.name) for c in table.constraints}


def test_cli_sanitizes_configuration_and_database_failures(monkeypatch,capsys):
    def fail(*args,**kwargs):raise RuntimeError('FICTIONAL_PRIVATE_MARKER')
    monkeypatch.setattr(m,'load_target',fail)
    assert m.main(['status','--target','dev'])==1
    result=capsys.readouterr()
    assert 'FICTIONAL_PRIVATE_MARKER' not in result.out+result.err
    assert 'Traceback' not in result.err


def test_cli_does_not_offer_development_reset_or_downgrade():
    with pytest.raises(SystemExit):m.main(['reset','--target','dev'])
    with pytest.raises(SystemExit):m.main(['downgrade','--target','dev'])


@pytest.mark.parametrize('reason',['lock','unversioned','revision'])
def test_preflight_refuses_busy_unversioned_or_unknown_targets(reason,monkeypatch):
    target=m.load_target('dev','migration',environ={'MIGRATION_DATABASE_URL':DEV})
    monkeypatch.setattr(m,'assert_permissions',lambda connection,target:None)
    class Context:
        def get_current_heads(self):return ('unrecognized',) if reason=='revision' else ()
    monkeypatch.setattr(m,'migration_context',lambda connection:Context())
    class Connection:
        def scalar(self,statement):
            if 'pg_try_advisory' in str(statement):return reason!='lock'
            return 1
    with pytest.raises(m.MigrationSafetyError):m.prepare_migration(Connection(),target)


@pytest.mark.parametrize('admin_position',range(5))
def test_administrative_role_attributes_stop_before_schema_work(admin_position,monkeypatch):
    target=m.load_target('dev','migration',environ={'MIGRATION_DATABASE_URL':DEV})
    monkeypatch.setattr(m,'assert_identity',lambda connection,target:None)
    class Result:
        def one(self):return tuple(i==admin_position for i in range(5))
    class Connection:
        def execute(self,statement):return Result()
        def scalar(self,statement):pytest.fail('Should reject role before additional catalog work')
    with pytest.raises(m.MigrationSafetyError):m.assert_permissions(Connection(),target)


def test_cli_hides_raw_driver_failure_after_configuration(monkeypatch,capsys):
    target=m.load_target('dev','migration',environ={'MIGRATION_DATABASE_URL':DEV})
    monkeypatch.setattr(m,'load_target',lambda *args,**kwargs:target)
    def denied(*args,**kwargs):raise RuntimeError('FICTIONAL_DRIVER_PASSWORD')
    monkeypatch.setattr(m,'execute',denied)
    assert m.main(['upgrade','--target','dev'])==1
    result=capsys.readouterr()
    assert 'FICTIONAL_DRIVER_PASSWORD' not in result.out+result.err
    assert 'Traceback' not in result.err



def test_postgresql18_not_null_catalog_entries_do_not_count_as_named_model_constraints():
    class Result:
        def mappings(self):return self
        def all(self):return [
            {'conname':'users_email_not_null','contype':'n','convalidated':True,'definition':'NOT NULL email'},
            {'conname':'pk_users','contype':'p','convalidated':True,'definition':'PRIMARY KEY (id)'},
            {'conname':'ck_users_normalized_email','contype':'c','convalidated':True,'definition':'CHECK (length(email) > 0)'},
            {'conname':'unexpected_exclusion','contype':'x','convalidated':True,'definition':'EXCLUDE'},
        ]
    class Connection:
        def execute(self,*args,**kwargs):return Result()
    constraints=m.model_constraints(Connection(),'users')
    assert [row['conname'] for row in constraints]==['pk_users','ck_users_normalized_email','unexpected_exclusion']



def test_only_correct_empty_alembic_metadata_is_accepted_after_test_downgrade(monkeypatch):
    from sqlalchemy import String
    class Inspector:
        def get_table_names(self,**kwargs):return ['alembic_version']
        def get_columns(self,*args,**kwargs):return [{'name':'version_num','type':String(32),'nullable':False}]
        def get_pk_constraint(self,*args,**kwargs):return {'name':'alembic_version_pk','constrained_columns':['version_num']}
    class Result:
        def all(self):return ['alembic_version','alembic_version_pk']
    class Connection:
        def scalars(self,*args,**kwargs):return Result()
    inspector=Inspector()
    monkeypatch.setattr(m,'inspect',lambda connection:inspector)
    assert m.empty_revision_table(Connection()) is True
    monkeypatch.setattr(inspector,'get_table_names',lambda **kwargs:['alembic_version','unversioned_business_table'])
    assert m.empty_revision_table(Connection()) is False
