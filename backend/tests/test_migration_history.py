"""Each step of the database's history adds what it says and nothing else, and older versions keep their shape."""
from io import StringIO

from alembic import command
from alembic.script import ScriptDirectory

from backend.app.database import migrations as m


def test_revision_seven_and_outbox_shape_preserve_prior_schema():
    from backend.app.database.models import NotificationOutbox
    from sqlalchemy import UniqueConstraint
    assert m.REVISION=='20261226_0037'
    for suffix in range(1,7):
        table=m.metadata_for_revision(f'20261017_{suffix:04}').tables['stocktracker.notification_outbox']
        assert 'event_id' not in table.c and table.c.subscription_id.nullable is False
        assert table.c.channel.type.enums==['EMAIL','TELEGRAM']
    table=NotificationOutbox.__table__
    assert {'event_id','recipient_id','product_id','source_subscription_id'}<=set(table.c.keys())
    assert table.c.subscription_id.nullable
    assert any(isinstance(c,UniqueConstraint) and list(c.columns.keys())==['event_id','recipient_id','channel'] for c in table.constraints)
    buffer=StringIO();command.upgrade(m.alembic_config(output_buffer=buffer),'20261017_0006:20261017_0007',sql=True)
    sql=buffer.getvalue()
    assert 'ADD COLUMN event_id UUID' in sql and 'CREATE TABLE' not in sql
    assert 'INTERNAL' in sql and 'CANCELED' in sql
    assert 'POSTCOMPILE' not in sql


def test_new_scheduler_schema_is_minimal_and_old_snapshots_frozen():
    assert m.REVISION=='20261226_0037'
    for rev in ('20261017_0001','20261017_0002','20261017_0003','20261017_0004'):
        old=m.metadata_for_revision(rev)
        assert 'scheduler_turn' not in old.tables['stocktracker.users'].c
        assert 'scheduler_retry_at' not in old.tables['stocktracker.products'].c
    latest=m.metadata_for_revision(m.REVISION)
    assert len(m.metadata_for_revision('20261017_0007').tables)==10
    assert len(m.metadata_for_revision('20261017_0008').tables)==11
    assert len(latest.tables)==41
    assert latest.tables['stocktracker.users'].c.scheduler_turn.nullable is False
    assert latest.tables['stocktracker.products'].c.scheduler_retry_at.nullable


def test_revision_five_is_additive_and_keeps_historical_users_products_exact():
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy import create_mock_engine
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
    assert m.REVISION=='20261226_0037'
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


def test_schema_nine_and_frozen_eight():
    assert m.REVISION=='20261226_0037'
    old=m.metadata_for_revision('20261017_0008')
    assert len(old.tables)==11 and 'telegram_binding_id' not in old.tables['stocktracker.notification_outbox'].c
    current=m.metadata_for_revision(m.REVISION)
    assert len(current.tables)==41
    assert len(m.metadata_for_revision('20261017_0009').tables)==13
    buffer=StringIO();command.upgrade(m.alembic_config(output_buffer=buffer),'20261017_0008:20261017_0009',sql=True)
    sql=buffer.getvalue()
    assert 'CREATE TABLE stocktracker.telegram_bindings' in sql
    assert 'CREATE TABLE stocktracker.telegram_link_challenges' in sql
    assert 'POSTCOMPILE' not in sql and 'TRUNCATE' not in sql


def test_reliability_schema_is_additive_and_frozen_nine_is_exact():
    from backend.app.database.models import NotificationOutbox,NotificationDeliveryAttempt
    assert m.REVISION=='20261226_0037'
    assert NotificationDeliveryAttempt.__tablename__=='notification_delivery_attempts'
    for name in ('claim_digest','lease_generation','claimed_at','lease_expires_at','dispatch_started_at','active_attempt_id','terminal_reason'):
        assert name in NotificationOutbox.__table__.c
        assert name not in m.metadata_for_revision('20261017_0009').tables['stocktracker.notification_outbox'].c
    assert len(m.REVISION_TABLES['20261017_0009'])==13
    assert len(m.TABLES)==41


def test_frozen_ten_sql_is_literal_additive_and_ledger_update_is_denied():
    assert ScriptDirectory.from_config(m.alembic_config()).get_heads()==['20261226_0037']
    buffer=StringIO()
    command.upgrade(m.alembic_config(output_buffer=buffer),'20261017_0009:20261017_0010',sql=True)
    sql=buffer.getvalue()
    assert 'CREATE TABLE stocktracker.notification_delivery_attempts' in sql
    assert 'REVOKE UPDATE' in sql and 'notification_delivery_attempts' in sql
    assert all(value not in sql for value in ('POSTCOMPILE','TRUNCATE','DROP TABLE'))
    from backend.app.database.models import NotificationOutbox
    checks={str(c.name):str(c.sqltext) for c in NotificationOutbox.__table__.constraints if hasattr(c,'sqltext')}
    assert 'ck_notification_outbox_delivery_attempt_limit' in checks


def test_jobs_revision_is_additive_seedless_and_preserves_old_metadata():
    scripts = ScriptDirectory.from_config(m.alembic_config())
    assert scripts.get_heads() == ['20261226_0037']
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
        if old_revision not in {m.REVISION, '20261101_0026', '20261223_0027','20261224_0028','20261224_0029','20261224_0030','20261224_0031','20261224_0032','20261224_0033','20261224_0034','20261225_0035','20261225_0036', '20261027_0022','20261028_0024','20261029_0025','20261027_0023', '20261025_0021', '20261025_0020', '20261025_0019', '20261024_0018', '20261021_0013', '20261021_0014', '20261021_0015', '20261023_0016', '20261023_0017'}:
            assert 'stocktracker.real_check_jobs' not in old.tables
            assert 'real_check_turn' not in old.tables['stocktracker.users'].c
    assert len(m.metadata_for_revision('20261020_0012').tables) == 17
    assert len(m.metadata_for_revision(m.REVISION).tables) ==41


def test_recurring_schema_preserves_frozen_thirteen_and_legacy_nullable_observations():
    assert ScriptDirectory.from_config(m.alembic_config()).get_heads() == ['20261226_0037']
    old = m.metadata_for_revision('20261021_0013')
    assert len(old.tables) == 18
    assert 'real_job_id' not in old.tables['stocktracker.stock_check_attempts'].c
    job = old.tables['stocktracker.real_check_jobs']
    assert 'cycle_number' not in job.c and 'kind' not in job.c
    unique = next(c for c in job.constraints if str(c.name) == 'uq_real_check_jobs_stream')
    assert list(unique.columns.keys()) == ['stream_id']
    from backend.app.database.models import StockCheckAttempt
    assert StockCheckAttempt.__table__.c.real_job_id.nullable
    assert StockCheckAttempt.__table__.c.real_job_id.server_default is None
    output = StringIO()
    command.upgrade(m.alembic_config(output_buffer=output), '20261021_0013:20261021_0014', sql=True)
    sql = output.getvalue()
    assert 'CREATE TABLE stocktracker.real_check_beneficiaries' in sql
    assert 'INSERT INTO ' not in sql
    assert 'REVOKE UPDATE,DELETE ON stocktracker.real_check_beneficiaries' in sql


def test_schema_preserves_historical_offline_jobs_and_adds_closed_controls():
    scripts = ScriptDirectory.from_config(m.alembic_config())
    assert scripts.get_heads() == ['20261226_0037']
    old = m.metadata_for_revision('20261021_0015')
    new = m.metadata_for_revision(m.REVISION)
    assert 'stocktracker.provider_execution_controls' not in old.tables
    assert 'stocktracker.provider_execution_controls' in new.tables
    assert 'source_origin' not in old.tables['stocktracker.real_check_jobs'].c
    assert 'source_origin' in new.tables['stocktracker.real_check_jobs'].c
    assert 'ck_real_check_jobs_kind' in {str(c.name) for c in old.tables['stocktracker.real_check_jobs'].constraints}
    assert all('ck_real_check_jobs_ck_' not in str(c.name) for c in old.tables['stocktracker.real_check_jobs'].constraints)


def test_additive_migration_uses_exact_existing_check_name():
    output = StringIO()
    command.upgrade(m.alembic_config(output_buffer=output), '20261021_0015:20261023_0016', sql=True)
    assert 'DROP CONSTRAINT ck_real_check_jobs_kind' in output.getvalue()
    assert 'ck_real_check_jobs_ck_' not in output.getvalue()


def test_usd_migration_keeps_sixteen_historical_billing_shapes_unchanged():
    assert ScriptDirectory.from_config(m.alembic_config()).get_heads() == ['20261226_0037']
    for revision in (r for r in m.REVISION_TABLES if r not in {'20261023_0017','20261024_0018','20261025_0019','20261025_0020','20261025_0021','20261027_0022','20261027_0023','20261028_0024','20261029_0025','20261101_0026', '20261223_0027','20261224_0028','20261224_0029','20261224_0030','20261224_0031','20261224_0032','20261224_0033','20261224_0034','20261225_0035','20261225_0036',m.REVISION}):
        old = m.metadata_for_revision(revision)
        for name in ('provider_quota_windows','provider_quota_reservations'):
            if 'stocktracker.'+name in old.tables:
                assert 'billing_unit' not in old.tables['stocktracker.'+name].c
    for revision in ('20261023_0017', '20261024_0018', '20261025_0019', '20261025_0020', m.REVISION):
        assert all('billing_unit' in m.metadata_for_revision(revision).tables['stocktracker.'+name].c
            for name in ('provider_quota_windows','provider_quota_reservations'))
    latest = m.metadata_for_revision(m.REVISION)
    assert all('billing_unit' in latest.tables['stocktracker.'+name].c
        for name in ('provider_quota_windows','provider_quota_reservations'))
    old = m.metadata_for_revision('20261023_0016')
    assert 'source_origin' in old.tables['stocktracker.real_check_jobs'].c
    assert len(old.tables) == 22 and len(latest.tables) ==41
    previous=m.metadata_for_revision('20261023_0017')
    assert len(previous.tables)==22 and all('billing_unit' in previous.tables['stocktracker.'+name].c for name in ('provider_quota_windows','provider_quota_reservations'))


def test_additive_one_shot_schema_keeps_the_previous_seventeen_revisions():
    old=m.metadata_for_revision('20261023_0017')
    latest=m.metadata_for_revision('20261027_0022')
    assert len(old.tables)==22 and sum(len(t.constraints) for t in old.tables.values())==214
    assert len(latest.tables)==23 and sum(len(t.constraints) for t in latest.tables.values())==228
    assert 'stocktracker.clair_one_shot_authorizations' not in old.tables
    output=StringIO()
    command.upgrade(m.alembic_config(output_buffer=output),'20261023_0017:20261024_0018',sql=True)
    sql=output.getvalue()
    assert sql.count('CREATE TABLE ')==1 and 'DROP ' not in sql
    assert 'INSERT INTO ' not in sql
    assert 'REVOKE INSERT,UPDATE,DELETE ON stocktracker.clair_one_shot_authorizations' in sql
    assert 'GRANT UPDATE(consented_at)' in sql
    assert 'UPDATE stocktracker.user_subscriptions' not in sql


def test_historical_alert_delivery_prohibition_is_preserved():
    for revision in m.REVISION_TABLES:
        table = m.metadata_for_revision(revision).tables.get('stocktracker.tracking_alert_decisions')
        if table is None: continue
        constraint = next(c for c in table.constraints if str(c.name).endswith('_offline_only'))
        assert 'NOT delivery_allowed' in str(constraint.sqltext)
        assert ('NATIVE_HTTPS' in str(constraint.sqltext)) == (revision in {'20261025_0019','20261025_0020','20261025_0021','20261027_0022','20261028_0024','20261029_0025','20261027_0023','20261101_0026', '20261223_0027','20261224_0028','20261224_0029','20261224_0030','20261224_0031','20261224_0032','20261224_0033','20261224_0034','20261225_0035','20261225_0036',m.REVISION})


def test_native_migration_extends_only_provenance_not_delivery_or_funding():
    output = StringIO()
    command.upgrade(m.alembic_config(output_buffer=output), '20261024_0018:20261025_0019', sql=True)
    sql = output.getvalue()
    assert "origin IN ('OFFLINE_FIXTURE','NATIVE_HTTPS') AND NOT delivery_allowed" in sql
    assert 'CREATE TABLE' not in sql and 'DROP TABLE' not in sql and 'INSERT INTO' not in sql
    assert 'GRANT' not in sql and 'provider_quota' not in sql


def test_prior_nineteen_revisions_keep_exact_evidence_shape():
    for revision in m.REVISION_TABLES:
        window=m.metadata_for_revision(revision).tables.get('stocktracker.provider_quota_windows')
        if window is not None:
            assert ('evidence_mode' in window.c)==(revision in {'20261025_0020','20261025_0021','20261027_0022','20261028_0024','20261029_0025','20261027_0023','20261101_0026', '20261223_0027','20261224_0028','20261224_0029','20261224_0030','20261224_0031','20261224_0032','20261224_0033','20261224_0034','20261225_0035','20261225_0036',m.REVISION})
    assert ScriptDirectory.from_config(m.alembic_config()).get_revision('20261025_0020').down_revision=='20261025_0019'
    output=StringIO()
    command.upgrade(m.alembic_config(output_buffer=output),'20261025_0019:20261025_0020',sql=True)
    sql=output.getvalue()
    assert 'ADD COLUMN evidence_mode' in sql and "DEFAULT 'EXACT_ACCOUNT'" in sql
    assert 'CREATE TABLE' not in sql and 'DROP ' not in sql and 'INSERT INTO' not in sql
    assert 'GRANT' not in sql and 'UPDATE stocktracker.user_subscriptions' not in sql


def test_historical_0020_check_cannot_accept_the_new_snapshot_mode():
    def expression(revision):
        table=m.metadata_for_revision(revision).tables['stocktracker.provider_quota_windows']
        return str(next(c.sqltext for c in table.constraints if str(c.name)=='ck_provider_quota_windows_evidence_mode'))
    assert 'ASA_FREE_SNAPSHOT' not in expression('20261025_0020')
    assert 'ASA_FREE_SNAPSHOT' in expression('20261025_0021')


def test_migration_replaces_only_the_exact_named_evidence_check():
    output=StringIO()
    command.upgrade(m.alembic_config(output_buffer=output),'20261025_0020:20261025_0021',sql=True)
    sql=output.getvalue()
    assert 'DROP CONSTRAINT ck_provider_quota_windows_evidence_mode;' in sql
    assert 'ck_provider_quota_windows_ck_' not in sql
    assert 'ASA_FREE_SNAPSHOT' in sql
    assert all(token not in sql for token in ['DROP TABLE','DROP COLUMN','CREATE TABLE','GRANT ',
        'UPDATE stocktracker.provider_quota_windows','UPDATE stocktracker.user_subscriptions'])


def test_migration_retains_prior_schema_and_unresolved_index_for_normal_jobs():
    old=m.metadata_for_revision('20261025_0021')
    new=m.metadata_for_revision('20261027_0022')
    assert 'asa_successor_of' not in old.tables['stocktracker.real_check_jobs'].c
    assert 'asa_retained_debit_id' not in old.tables['stocktracker.provider_quota_windows'].c
    previous=next(i for i in old.tables['stocktracker.real_check_jobs'].indexes if i.name=='uq_real_check_jobs_unresolved')
    assert str(previous.dialect_options['postgresql']['where'])=="state IN ('READY','LEASED','INTENT','RECONCILE','VALIDATED_OFFLINE')"
    assert len(new.tables)==23 and sum(len(t.constraints) for t in new.tables.values())==228
    out=StringIO();command.upgrade(m.alembic_config(output_buffer=out),'20261025_0021:20261027_0022',sql=True)
    sql=out.getvalue()
    assert 'asa_successor_of IS NULL' in sql and 'asa_successor_of IS NOT NULL' in sql
    assert 'verified_remaining >= 10' in sql and 'RESTRICT' in sql
    business_sql='\n'.join(line for line in sql.splitlines() if not line.startswith('UPDATE stocktracker.alembic_version '))
    assert 'UPDATE stocktracker.' not in business_sql and 'DELETE FROM stocktracker.' not in business_sql


def test_lifecycle_only_revision_keeps_its_original_indexes():
    table=m.metadata_for_revision('20261021_0013').tables['stocktracker.real_check_jobs']
    assert {i.name for i in table.indexes}=={'ix_real_check_jobs_state_expiry'}


def test_additive_offline_plan_schema_preserves_all_twenty_two_old_revisions():
    old=m.metadata_for_revision('20261027_0022');new=m.metadata_for_revision('20261027_0023')
    assert len(old.tables)==23 and sum(len(t.constraints) for t in old.tables.values())==228
    assert len(new.tables)==25 and sum(len(t.constraints) for t in new.tables.values())==243
    out=StringIO();command.upgrade(m.alembic_config(output_buffer=out),'20261027_0022:20261027_0023',sql=True)
    sql=out.getvalue();assert sql.count('CREATE TABLE ')==2 and 'DROP ' not in sql and 'INSERT INTO ' not in sql
    assert 'GRANT UPDATE (consented_at,revoked_at)' in sql
    assert 'UPDATE stocktracker.user_subscriptions' not in sql


def test_grant_migration_retains_the_offline_historical_constraint():
    assert m.REVISION=='20261226_0037'
    for revision in ['20261027_0023','20261028_0024','20261029_0025']:
        table=m.metadata_for_revision(revision).tables['stocktracker.monitoring_grants']
        check=next(c for c in table.constraints if str(c.name).endswith('_offline_only'))
        assert 'NATIVE_HTTPS' not in str(check.sqltext)
    current=m.metadata_for_revision(m.REVISION)
    assert len(current.tables)==41 and sum(len(t.constraints) for t in current.tables.values())==305
    check=next(c for c in current.tables['stocktracker.monitoring_grants'].constraints if str(c.name).endswith('_offline_only'))
    assert 'NATIVE_HTTPS' in str(check.sqltext)
    output=StringIO();command.upgrade(m.alembic_config(output_buffer=output),'20261029_0025:20261101_0026',sql=True)
    sql=output.getvalue()
    assert 'CREATE TABLE' not in sql and 'INSERT INTO stocktracker.' not in sql
    assert all('UPDATE stocktracker.'+table+' ' not in sql for table in m.TABLES)


def test_additive_migration_and_all_previous_tables_are_preserved():
    old, new = m.metadata_for_revision('20261028_0024'), m.metadata_for_revision(m.REVISION)
    assert len(old.tables) == 25 and sum(len(t.constraints) for t in old.tables.values()) == 247
    assert len(new.tables) ==41 and sum(len(t.constraints) for t in new.tables.values()) == 305
    for name, table in old.tables.items():
        assert list(table.c.keys()) == list(new.tables[name].c.keys())
        assert {str(c.name) for c in table.constraints} == {str(c.name) for c in new.tables[name].constraints}
    out = StringIO()
    command.upgrade(m.alembic_config(output_buffer=out), '20261028_0024:20261029_0025', sql=True)
    sql = out.getvalue()
    assert sql.count('CREATE TABLE ') == 2
    assert 'DROP ' not in sql and 'UPDATE stocktracker.users' not in sql and 'ALTER TABLE stocktracker.users' not in sql
