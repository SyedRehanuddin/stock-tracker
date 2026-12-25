"""Explicit local migration commands; no connections or private configuration at import."""
import argparse
import json
import os
from pathlib import Path
from typing import Mapping

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from dotenv import dotenv_values
from sqlalchemy import CheckConstraint, MetaData, String, inspect, text

from .base import Base
from . import models  # Register declarations only.
from ..auth import models as auth_models, recovery_models
from ..quotas import controls as provider_controls
from ..real_checks import one_shot_models,recurring_models
from ..tracker import models as tracker_models
from .config import DatabaseSettings
from .session import build_engine
from .schema_history import subscription_before_labels, attempts_before_progression, users_before_scheduler, products_before_scheduler, attempts_before_events, subscription_before_notifications, events_before_notifications, outbox_before_notifications
from .safety import DatabaseSafetyError, Target, assert_identity, hosted_database, verify_permissions
from .schema_history import users_before_email,outbox_before_email,outbox_before_telegram,outbox_before_reliability
from .schema_history import products_before_tracking, attempts_before_tracking

ROOT = Path(__file__).resolve().parents[3]
SCHEMA = 'stocktracker'
REVISION = '20261225_0036'
INITIAL_TABLES = {'users','products','user_subscriptions','stock_check_attempts','notification_outbox','user_settings'}
PRE_EVENT_TABLES = INITIAL_TABLES | {'password_credentials','auth_sessions','auth_rate_limits'}
PRE_EMAIL_TABLES = PRE_EVENT_TABLES | {'stock_events'}
PRE_TELEGRAM_TABLES = PRE_EMAIL_TABLES | {'email_test_attempts'}
PRE_RELIABILITY_TABLES = PRE_TELEGRAM_TABLES | {'telegram_link_challenges','telegram_bindings'}
PRE_TRACKING_TABLES = PRE_RELIABILITY_TABLES | {'notification_delivery_attempts'}
PRE_QUOTA_TABLES = PRE_TRACKING_TABLES | {'observation_streams'}
PRE_JOB_TABLES = PRE_QUOTA_TABLES | {'provider_quota_windows','provider_quota_reservations'}
PRE_EXECUTION_TABLES = PRE_JOB_TABLES | {'real_check_jobs'}
PRE_ALERT_TABLES = PRE_EXECUTION_TABLES | {'real_check_beneficiaries'}
PRE_PROVIDER_TABLES = PRE_ALERT_TABLES | {'tracking_alert_preferences', 'tracking_alert_decisions'}
PRE_ONE_SHOT_TABLES = PRE_PROVIDER_TABLES | {'provider_execution_controls'}
PRE_RECURRING_TABLES = PRE_ONE_SHOT_TABLES | {'clair_one_shot_authorizations'}
PRE_RECOVERY_TABLES = PRE_RECURRING_TABLES | {'monitoring_grants','monitoring_grant_jobs'}
PRE_TRACKER_TABLES = PRE_RECOVERY_TABLES | {'account_recovery_challenges','account_email_proofs'}
PRE_DETAIL_TABLES = PRE_TRACKER_TABLES | {'tracker_items','tracker_prices','tracker_watches','tracker_alerts','tracker_telegram','tracker_usage'}
PRE_BOT_TABLES = PRE_DETAIL_TABLES | {'tracker_details','tracker_facts'}
PRE_MAIL_TABLES = PRE_BOT_TABLES | {'tracker_bot_updates'}
PRE_CHOICE_TABLES = PRE_MAIL_TABLES | {'tracker_emails'}
PRE_SHARE_TABLES = PRE_CHOICE_TABLES | {'tracker_choices'}
PRE_PURCHASE_TABLES = PRE_SHARE_TABLES | {'tracker_shares'}
TABLES = PRE_PURCHASE_TABLES | {'tracker_purchases'}
REVISION_TABLES = {'20261017_0001':INITIAL_TABLES, **{r:PRE_EVENT_TABLES for r in ('20261017_0002','20261017_0003','20261017_0004','20261017_0005')}, '20261017_0006':PRE_EMAIL_TABLES, '20261017_0007':PRE_EMAIL_TABLES, '20261017_0008':PRE_TELEGRAM_TABLES, '20261017_0009':PRE_RELIABILITY_TABLES, '20261017_0010':PRE_TRACKING_TABLES, '20261020_0011':PRE_QUOTA_TABLES, '20261020_0012':PRE_JOB_TABLES, '20261021_0013':PRE_EXECUTION_TABLES, '20261021_0014':PRE_ALERT_TABLES, '20261021_0015':PRE_PROVIDER_TABLES, '20261023_0016':PRE_ONE_SHOT_TABLES, '20261023_0017':PRE_ONE_SHOT_TABLES, '20261024_0018':PRE_RECURRING_TABLES, '20261025_0019':PRE_RECURRING_TABLES, '20261025_0020':PRE_RECURRING_TABLES, '20261025_0021':PRE_RECURRING_TABLES, '20261027_0022':PRE_RECURRING_TABLES, '20261027_0023':PRE_RECOVERY_TABLES, '20261028_0024':PRE_RECOVERY_TABLES, '20261029_0025':PRE_TRACKER_TABLES, '20261101_0026':PRE_TRACKER_TABLES, '20261223_0027':PRE_DETAIL_TABLES, '20261224_0028':PRE_BOT_TABLES, '20261224_0029':PRE_MAIL_TABLES, '20261224_0030':PRE_CHOICE_TABLES, '20261224_0031':PRE_SHARE_TABLES, '20261224_0032':PRE_PURCHASE_TABLES, '20261224_0033':TABLES, '20261224_0034':TABLES, '20261225_0035':TABLES, REVISION:TABLES}


MigrationSafetyError = DatabaseSafetyError  # Backwards-compatible public CLI safety error.


def load_target(name: str, purpose: str, *, environ: Mapping[str,str] | None = None, env_file: Path | None = None) -> Target:
    allowed = {
        ('dev','migration'):('MIGRATION_DATABASE_URL','stocktracker_v2','stocktracker_migrator'),
        ('hosted','migration'):('HOSTED_MIGRATION_DATABASE_URL','stocktracker_v2','stocktracker_migrator'),
        ('test','migration'):('TEST_MIGRATION_DATABASE_URL','stocktracker_v2_test','stocktracker_migrator'),
        ('test','application'):('TEST_DATABASE_URL','stocktracker_v2_test','stocktracker_app'),
    }
    if (name,purpose) not in allowed:
        raise MigrationSafetyError('Unsupported local database target/purpose.')
    key,database,role = allowed[name,purpose]
    environment = os.environ if environ is None else environ
    try:
        if key in environment:
            value = environment[key]
        elif env_file is not None:
            # Runtime configuration loading only; never display or copy the file.
            with Path(env_file).open(encoding='utf-8') as stream:
                value = dotenv_values(stream=stream,interpolate=False).get(key)
        else:
            value = None
        settings = DatabaseSettings.from_url(value)
        if name=='hosted':hosted_database(settings,role)
        elif settings.url.host not in {'127.0.0.1','localhost','::1'} or settings.url.database != database or settings.url.username != role:
            raise ValueError
    except Exception:
        raise MigrationSafetyError(f'{key} must configure its dedicated local database and restricted role; details withheld.') from None
    return Target(settings,database,role,name,purpose)


def assert_permissions(connection, target: Target) -> None:
    # Preserve this module's established public safety hooks for CLI/tests.
    assert_identity(connection,target)
    verify_permissions(connection,target)


def alembic_config(*, connection=None, target=None, output_buffer=None) -> Config:
    config = Config(str(ROOT/'alembic.ini'),output_buffer=output_buffer)
    if connection is not None:config.attributes['connection']=connection
    if target is not None:config.attributes['target']=target
    return config


def include_name(name, type_, parents):
    if type_=='schema':return name==SCHEMA
    return parents.get('schema_name',SCHEMA)==SCHEMA


def migration_context(connection) -> MigrationContext:
    return MigrationContext.configure(connection,opts={
        'version_table_schema':SCHEMA,'include_schemas':True,
        'include_name':include_name,'compare_type':True,'compare_server_default':True,
    })


def _canonical_check(connection, table_name: str, expression: str):
    # PostgreSQL parses/plans both expressions against the same real table.
    # LIMIT 0/EXPLAIN never executes data reads or the CHECK expression.
    quoted = connection.dialect.identifier_preparer.quote(table_name)
    plan = connection.execute(text(f'EXPLAIN (VERBOSE, FORMAT JSON) SELECT ({expression}) FROM stocktracker.{quoted} LIMIT 0')).scalar_one()
    return plan[0]['Plan']['Output']


def model_constraints(connection, table_name: str):
    rows = connection.execute(text("SELECT conname,contype,convalidated,COALESCE((to_jsonb(c)->>'conenforced')::boolean,true) AS conenforced,pg_get_constraintdef(oid) AS definition FROM pg_constraint c WHERE conrelid=to_regclass(:qualified)"),{'qualified':f'{SCHEMA}.{table_name}'}).mappings().all()
    # PostgreSQL 18 catalogs column NOT NULL separately. SQLAlchemy models
    # nullability on Column; compare_metadata verifies it. Preserve every other
    # type so unexpected exclusions/triggers still register as drift.
    return [row for row in rows if row['contype']!='n']


def metadata_for_revision(revision: str):
    if revision not in REVISION_TABLES:
        raise MigrationSafetyError('Unknown schema revision; no automatic repair is allowed.')
    metadata = MetaData(schema=SCHEMA, naming_convention=Base.metadata.naming_convention)
    for table in Base.metadata.sorted_tables:
        if table.name in REVISION_TABLES[revision]:
            if table.name=='users' and revision in {'20261017_0001','20261017_0002','20261017_0003','20261017_0004'}:
                users_before_scheduler(metadata)
            elif table.name=='users' and revision not in {'20261017_0008','20261017_0009','20261017_0010','20261020_0011','20261020_0012','20261021_0013','20261021_0014','20261021_0015','20261023_0016','20261023_0017','20261024_0018','20261025_0019','20261025_0020','20261025_0021','20261027_0022','20261029_0025', '20261028_0024', '20261027_0023','20261101_0026','20261223_0027','20261224_0028','20261224_0029','20261224_0030','20261224_0031','20261224_0032','20261224_0033','20261224_0034','20261225_0035',REVISION}:
                users_before_email(metadata)
            elif table.name=='products' and revision in {'20261017_0001','20261017_0002','20261017_0003','20261017_0004'}:
                products_before_scheduler(metadata)
            elif table.name=='products' and revision not in {'20261020_0011','20261020_0012','20261021_0013','20261021_0014','20261021_0015','20261023_0016','20261023_0017','20261024_0018','20261025_0019','20261025_0020','20261025_0021','20261027_0022','20261029_0025', '20261028_0024', '20261027_0023','20261101_0026','20261223_0027','20261224_0028','20261224_0029','20261224_0030','20261224_0031','20261224_0032','20261224_0033','20261224_0034','20261225_0035',REVISION}:
                products_before_tracking(metadata)
            elif table.name=='user_subscriptions' and revision not in {'20261017_0007','20261017_0008','20261017_0009','20261017_0010','20261020_0011','20261020_0012','20261021_0013','20261021_0014','20261021_0015','20261023_0016','20261023_0017','20261024_0018','20261025_0019','20261025_0020','20261025_0021','20261027_0022','20261029_0025', '20261028_0024', '20261027_0023','20261101_0026','20261223_0027','20261224_0028','20261224_0029','20261224_0030','20261224_0031','20261224_0032','20261224_0033','20261224_0034','20261225_0035',REVISION}:
                subscription_before_notifications(metadata,label=revision not in {'20261017_0001','20261017_0002'})
            elif table.name=='notification_outbox' and revision=='20261017_0009':
                outbox_before_reliability(metadata)
            elif table.name=='notification_outbox' and revision=='20261017_0008':
                outbox_before_telegram(metadata)
            elif table.name=='notification_outbox' and revision=='20261017_0007':
                outbox_before_email(metadata)
            elif table.name=='notification_outbox' and revision not in {'20261017_0010','20261020_0011','20261020_0012','20261021_0013','20261021_0014','20261021_0015','20261023_0016','20261023_0017','20261024_0018','20261025_0019','20261025_0020','20261025_0021','20261027_0022','20261029_0025', '20261028_0024', '20261027_0023','20261101_0026','20261223_0027','20261224_0028','20261224_0029','20261224_0030','20261224_0031','20261224_0032','20261224_0033','20261224_0034','20261225_0035',REVISION}:
                outbox_before_notifications(metadata)
            elif table.name=='stock_events' and revision=='20261017_0006':
                events_before_notifications(metadata)
            elif table.name=='stock_check_attempts' and revision in {'20261017_0001','20261017_0002','20261017_0003'}:
                attempts_before_progression(metadata)
            elif table.name=='stock_check_attempts' and revision in {'20261017_0004','20261017_0005'}:
                attempts_before_events(metadata)
            elif table.name=='stock_check_attempts' and revision not in {'20261020_0011','20261020_0012','20261021_0013','20261021_0014','20261021_0015','20261023_0016','20261023_0017','20261024_0018','20261025_0019','20261025_0020','20261025_0021','20261027_0022','20261029_0025', '20261028_0024', '20261027_0023','20261101_0026','20261223_0027','20261224_0028','20261224_0029','20261224_0030','20261224_0031','20261224_0032','20261224_0033','20261224_0034','20261225_0035',REVISION}:
                attempts_before_tracking(metadata)
            elif table.name == 'real_check_jobs' and revision == '20261021_0013':
                from ..real_checks.history import jobs_before_cycles
                jobs_before_cycles(metadata)
            else:
                table.to_metadata(metadata)
    if revision not in {REVISION, '20261223_0027','20261224_0028','20261224_0029','20261224_0030','20261224_0031','20261224_0032','20261224_0033','20261224_0034','20261225_0035', '20261101_0026', '20261029_0025', '20261028_0024', '20261027_0023','20261027_0022'}:
        for name, columns in [('provider_quota_windows', ('asa_retained_job_id','asa_retained_debit_id','asa_stopped_revision')),
                              ('real_check_jobs', ('asa_successor_of',))]:
            table=metadata.tables.get('stocktracker.'+name)
            if table is None:continue
            for constraint in list(table.constraints):
                if (str(constraint.name).endswith('_asa_successor') or
                        str(constraint.name) in {'fk_quota_asa_retained_job','fk_quota_asa_retained_debit'}):
                    table.constraints.remove(constraint)
                    for fk in getattr(constraint,'elements',()):
                        table.foreign_keys.discard(fk);fk.parent.foreign_keys.discard(fk)
            for index in list(table.indexes):
                if index.name in {'uq_real_check_jobs_unresolved','uq_real_check_jobs_asa_unresolved'}:
                    table.indexes.remove(index)
            for column in columns:
                if column in table.c:table._columns.remove(table.c[column])
            if name=='real_check_jobs' and revision!='20261021_0013':
                from sqlalchemy import Index
                from ..real_checks.schema import UNRESOLVED
                Index('uq_real_check_jobs_unresolved',table.c.stream_id,unique=True,postgresql_where=text(UNRESOLVED))
    if revision not in {REVISION, '20261223_0027','20261224_0028','20261224_0029','20261224_0030','20261224_0031','20261224_0032','20261224_0033','20261224_0034','20261225_0035', '20261101_0026', '20261029_0025', '20261028_0024', '20261027_0023', '20261027_0022', '20261025_0021', '20261025_0020', '20261025_0019', '20261024_0018', '20261023_0017', '20261023_0016', '20261021_0015', '20261021_0014'}:
        attempts = metadata.tables['stocktracker.stock_check_attempts']
        if 'real_job_id' in attempts.c:
            for constraint in list(attempts.constraints):
                if str(constraint.name) in {'uq_stock_check_attempts_real_job', 'fk_stock_check_attempts_real_job_stream', 'ck_stock_check_attempts_real_job'}:
                    attempts.constraints.remove(constraint)
                    for fk in getattr(constraint, 'elements', ()):
                        attempts.foreign_keys.discard(fk)
                        fk.parent.foreign_keys.discard(fk)
            attempts._columns.remove(attempts.c.real_job_id)
    if revision not in {REVISION, '20261223_0027','20261224_0028','20261224_0029','20261224_0030','20261224_0031','20261224_0032','20261224_0033','20261224_0034','20261225_0035', '20261101_0026', '20261029_0025', '20261028_0024', '20261027_0023', '20261027_0022', '20261025_0021', '20261025_0020', '20261025_0019', '20261024_0018', '20261023_0017', '20261023_0016', '20261021_0015', '20261021_0013', '20261021_0014'}:
        users = metadata.tables['stocktracker.users']
        if 'real_check_turn' in users.c:
            for constraint in list(users.constraints):
                if str(constraint.name) == 'ck_users_real_check_turn':
                    users.constraints.remove(constraint)
            for index in list(users.indexes):
                if index.name == 'ix_users_real_check_turn':
                    users.indexes.remove(index)
            users._columns.remove(users.c.real_check_turn)
    if revision not in {REVISION, '20261223_0027','20261224_0028','20261224_0029','20261224_0030','20261224_0031','20261224_0032','20261224_0033','20261224_0034','20261225_0035', '20261101_0026', '20261029_0025', '20261028_0024', '20261027_0023', '20261027_0022', '20261025_0021', '20261025_0020', '20261025_0019', '20261024_0018', '20261023_0017', '20261023_0016', '20261021_0015'}:
        for name, constraint_name in [('observation_streams', 'uq_observation_streams_alert_reference'),
                                     ('stock_check_attempts', 'uq_stock_check_attempts_alert_reference')]:
            table = metadata.tables.get('stocktracker.' + name)
            if table is not None:
                for constraint in list(table.constraints):
                    if str(constraint.name) == constraint_name:
                        table.constraints.remove(constraint)
        beneficiaries = metadata.tables.get('stocktracker.real_check_beneficiaries')
        if beneficiaries is not None and 'alert_preference_revision' in beneficiaries.c:
            beneficiaries._columns.remove(beneficiaries.c.alert_preference_revision)
    if revision not in {REVISION, '20261223_0027','20261224_0028','20261224_0029','20261224_0030','20261224_0031','20261224_0032','20261224_0033','20261224_0034','20261225_0035', '20261101_0026', '20261029_0025', '20261028_0024', '20261027_0023', '20261027_0022', '20261025_0021', '20261025_0020', '20261025_0019', '20261024_0018', '20261023_0017', '20261023_0016'}:
        job = metadata.tables.get('stocktracker.real_check_jobs')
        if job is not None and 'source_origin' in job.c:
            for constraint in list(job.constraints):
                if str(constraint.name) in {'ck_real_check_jobs_kind', 'ck_real_check_jobs_origin'}:
                    job.constraints.remove(constraint)
            job.append_constraint(CheckConstraint("(kind = 'LIFECYCLE' AND cycle_number = 1 AND state <> 'COMPLETED') OR (kind = 'OFFLINE_EXECUTION' AND state <> 'VALIDATED_OFFLINE')", name='kind'))
            job._columns.remove(job.c.source_origin)
        reservations = metadata.tables.get('stocktracker.provider_quota_reservations')
        if reservations is not None:
            for index in list(reservations.indexes):
                if index.name == 'ix_provider_quota_dispatch': reservations.indexes.remove(index)
    if revision not in {REVISION, '20261223_0027','20261224_0028','20261224_0029','20261224_0030','20261224_0031','20261224_0032','20261224_0033','20261224_0034','20261225_0035', '20261101_0026', '20261029_0025', '20261028_0024', '20261027_0023', '20261027_0022', '20261025_0021', '20261025_0020', '20261025_0019', '20261024_0018', '20261023_0017'}:
        from ..quotas.schema import LEGACY_WINDOW_CHECKS
        for name in ('provider_quota_windows','provider_quota_reservations'):
            table = metadata.tables.get('stocktracker.'+name)
            if table is None: continue
            for constraint in list(table.constraints):
                if str(constraint.name) in {'uq_provider_quota_windows_billing_reference',
                        'fk_provider_quota_reservations_billing','ck_provider_quota_windows_provider_cost'}:
                    table.constraints.remove(constraint)
                    for fk in getattr(constraint,'elements',()):
                        table.foreign_keys.discard(fk); fk.parent.foreign_keys.discard(fk)
            table._columns.remove(table.c.billing_unit)
            if name == 'provider_quota_windows':
                table.append_constraint(CheckConstraint(LEGACY_WINDOW_CHECKS['provider_cost'],name='provider_cost'))
    if revision not in {REVISION, '20261223_0027','20261224_0028','20261224_0029','20261224_0030','20261224_0031','20261224_0032','20261224_0033','20261224_0034','20261225_0035', '20261101_0026', '20261029_0025', '20261028_0024', '20261027_0023', '20261027_0022', '20261025_0021', '20261025_0020'}:
        window = metadata.tables.get('stocktracker.provider_quota_windows')
        if window is not None:
            for constraint in list(window.constraints):
                if str(constraint.name) == 'ck_provider_quota_windows_evidence_mode':
                    window.constraints.remove(constraint)
            window._columns.remove(window.c.evidence_mode)
    elif revision == '20261025_0020':
        from ..quotas.schema import EVIDENCE_MODE_0020
        window = metadata.tables['stocktracker.provider_quota_windows']
        for constraint in list(window.constraints):
            if str(constraint.name) == 'ck_provider_quota_windows_evidence_mode':
                window.constraints.remove(constraint)
        window.append_constraint(CheckConstraint(EVIDENCE_MODE_0020,name='evidence_mode'))
    if revision not in {REVISION, '20261223_0027','20261224_0028','20261224_0029','20261224_0030','20261224_0031','20261224_0032','20261224_0033','20261224_0034','20261225_0035', '20261101_0026', '20261029_0025', '20261028_0024', '20261027_0023', '20261027_0022', '20261025_0021', '20261025_0020', '20261025_0019'}:
        decisions = metadata.tables.get('stocktracker.tracking_alert_decisions')
        if decisions is not None:
            for constraint in list(decisions.constraints):
                if str(constraint.name) == 'ck_tracking_alert_decisions_offline_only':
                    decisions.constraints.remove(constraint)
            decisions.append_constraint(CheckConstraint("origin = 'OFFLINE_FIXTURE' AND NOT delivery_allowed", name='offline_only'))
    if revision not in {'20261029_0025', '20261028_0024','20261101_0026','20261223_0027','20261224_0028','20261224_0029','20261224_0030','20261224_0031','20261224_0032','20261224_0033','20261224_0034','20261225_0035',REVISION}:
        from ..notification_delivery.tracking_schema import before_tracking_delivery
        before_tracking_delivery(metadata)
    if revision not in {REVISION, '20261223_0027','20261224_0028','20261224_0029','20261224_0030','20261224_0031','20261224_0032','20261224_0033','20261224_0034','20261225_0035', '20261101_0026'}:
        grant = metadata.tables.get('stocktracker.monitoring_grants')
        if grant is not None:
            for constraint in list(grant.constraints):
                if str(constraint.name) == 'ck_monitoring_grants_offline_only':
                    grant.constraints.remove(constraint)
            grant.append_constraint(CheckConstraint("provider_id = 'clair' AND source_origin = 'OFFLINE_FIXTURE'", name='offline_only'))
    watches = metadata.tables.get('stocktracker.tracker_watches')
    if watches is not None and revision in {'20261223_0027', '20261224_0028'}:
        watches._columns.remove(watches.c.paused)
    if watches is not None and revision != REVISION:
        watches._columns.remove(watches.c.flipkart_rejected_price)
    if watches is not None and revision not in {'20261225_0035', REVISION}:
        watches.constraints = {c for c in watches.constraints if 'other_id' not in str(c.name)}
        watches.indexes = {i for i in watches.indexes if i.name != 'ix_tracker_watches_other_id'}
        watches._columns.remove(watches.c.other_id)
    alerts = metadata.tables.get('stocktracker.tracker_alerts')
    if alerts is not None and revision in {'20261223_0027', '20261224_0028', '20261224_0029'}:
        alerts._columns.remove(alerts.c.mail_attempts)
        alerts._columns.remove(alerts.c.mailed_at)
    items = metadata.tables.get('stocktracker.tracker_items')
    if items is not None and revision not in {'20261224_0034', '20261225_0035', REVISION}:
        flipkart = revision == '20261224_0033'  # Its colours and sizes came later.
        for constraint in list(items.constraints):
            if str(constraint.name) == 'ck_tracker_items_asin':
                items.constraints.remove(constraint)
        items.append_constraint(CheckConstraint("asin ~ '^([A-Z0-9]{10}|itm[a-z0-9]{13})$'" if flipkart else "asin ~ '^[A-Z0-9]{10}$'", name='asin'))
        items.c.asin.type = String(16 if flipkart else 10)
    return metadata


def verify_schema(connection, *, revision: str = REVISION) -> dict:
    metadata = metadata_for_revision(revision)
    tables = REVISION_TABLES[revision]
    inspector = inspect(connection)
    if set(inspector.get_table_names(schema=SCHEMA)) != tables|{'alembic_version'}:
        raise MigrationSafetyError('Unexpected or missing project tables; no automatic repair is allowed.')
    if inspector.get_view_names(schema=SCHEMA) or inspector.get_materialized_view_names(schema=SCHEMA):
        raise MigrationSafetyError('Unexpected project views; no automatic repair is allowed.')
    if migration_context(connection).get_current_heads() != (revision,):
        raise MigrationSafetyError('Database revision is missing or unexpected.')
    if compare_metadata(migration_context(connection),metadata):
        raise MigrationSafetyError('Schema drift detected in columns, keys, defaults or indexes; no repair applied.')
    constraints_count = indexes_count = 0
    for table in metadata.sorted_tables:
        actual = model_constraints(connection,table.name)
        if {r['conname'] for r in actual} != {str(c.name) for c in table.constraints} or not all(r['convalidated'] and r['conenforced'] for r in actual):
            raise MigrationSafetyError('Constraint inventory or validation drift detected.')
        actual_checks = {r['conname']:r['definition'][6:] for r in actual if r['contype']=='c'}
        for constraint in table.constraints:
            if isinstance(constraint,CheckConstraint):
                expression = str(constraint.sqltext.compile(dialect=connection.dialect.__class__(paramstyle='named'),compile_kwargs={'literal_binds':True}))
                if _canonical_check(connection,table.name,expression) != _canonical_check(connection,table.name,actual_checks[str(constraint.name)]):
                    raise MigrationSafetyError('CHECK expression drift detected; no repair applied.')
        constraints_count += len(actual)
        indexes_count += len(inspector.get_indexes(table.name,schema=SCHEMA))
        privileges=('SELECT','INSERT','DELETE') if table.name in {'stock_events','email_test_attempts','notification_delivery_attempts','observation_streams','real_check_beneficiaries'} else ('SELECT','INSERT','UPDATE','DELETE')
        if table.name=='provider_quota_windows':
            privileges=('SELECT',)
            if connection.scalar(text("SELECT has_table_privilege('stocktracker_app',:table,'INSERT,UPDATE,DELETE')"),{'table':f'{SCHEMA}.{table.name}'}):
                raise MigrationSafetyError('Application must not configure or reset quota entitlements.')
            if connection.scalar(text("SELECT has_any_column_privilege('stocktracker_app',:table,'INSERT,UPDATE,REFERENCES')"),{'table':f'{SCHEMA}.{table.name}'}):
                raise MigrationSafetyError('Application must not have column-level quota entitlement write privileges.')
        elif table.name=='provider_quota_reservations':
            privileges=('SELECT','INSERT')
            if connection.scalar(text("SELECT has_table_privilege('stocktracker_app',:table,'UPDATE,DELETE')"),{'table':f'{SCHEMA}.{table.name}'}):
                raise MigrationSafetyError('Application must not rewrite or delete quota debit identities.')
            for column in table.columns:
                actual=connection.scalar(text("SELECT has_column_privilege('stocktracker_app',:table,:column,'UPDATE')"),{'table':f'{SCHEMA}.{table.name}','column':column.name})
                if actual != (column.name in {'state','dispatched_at','settled_at'}):
                    raise MigrationSafetyError('Quota lifecycle column privileges differ from the restricted policy.')
            if connection.scalar(text("SELECT has_any_column_privilege('stocktracker_app',:table,'REFERENCES')"),{'table':f'{SCHEMA}.{table.name}'}):
                raise MigrationSafetyError('Application must not gain quota ledger reference privileges.')
        if table.name == 'provider_execution_controls':
            privileges = ('SELECT',)
            if connection.scalar(text("SELECT has_table_privilege('stocktracker_app',:table,'INSERT,UPDATE,DELETE') OR has_any_column_privilege('stocktracker_app',:table,'INSERT,UPDATE,REFERENCES')"), {'table':f'{SCHEMA}.{table.name}'}):
                raise MigrationSafetyError('Application must not enable or rewrite provider approvals.')
        if table.name == 'clair_one_shot_authorizations':
            privileges = ('SELECT',)
            if connection.scalar(text("SELECT has_table_privilege('stocktracker_app',:table,'INSERT,UPDATE,DELETE') OR has_any_column_privilege('stocktracker_app',:table,'INSERT,REFERENCES')"), {'table':f'{SCHEMA}.{table.name}'}):
                raise MigrationSafetyError('Application must not provision one-shot authorizations.')
            for column in table.columns:
                actual = connection.scalar(text("SELECT has_column_privilege('stocktracker_app',:table,:column,'UPDATE')"), {'table':f'{SCHEMA}.{table.name}','column':column.name})
                if actual != (column.name == 'consented_at'):
                    raise MigrationSafetyError('One-shot authorization columns must remain operator-owned.')
        if table.name in {'monitoring_grants','monitoring_grant_jobs'}:
            privileges=('SELECT',)
            if connection.scalar(text("SELECT has_table_privilege('stocktracker_app',:table,'INSERT,UPDATE,DELETE') OR has_any_column_privilege('stocktracker_app',:table,'INSERT,REFERENCES')"),{'table':f'{SCHEMA}.{table.name}'}):
                raise MigrationSafetyError('Application must not provision recurring approvals or attempt links.')
            for column in table.columns:
                actual=connection.scalar(text("SELECT has_column_privilege('stocktracker_app',:table,:column,'UPDATE')"),{'table':f'{SCHEMA}.{table.name}','column':column.name})
                if actual != (table.name=='monitoring_grants' and column.name in {'consented_at','revoked_at'}):
                    raise MigrationSafetyError('Recurring operator plans and attempt identities are immutable to the application.')
        if table.name == 'real_check_beneficiaries':
            privileges = ('SELECT', 'INSERT')
            if connection.scalar(text("SELECT has_table_privilege('stocktracker_app',:table,'UPDATE,DELETE')"), {'table':f'{SCHEMA}.{table.name}'}):
                raise MigrationSafetyError('Application must not rewrite/delete claim beneficiary snapshots.')
            if connection.scalar(text("SELECT has_any_column_privilege('stocktracker_app',:table,'UPDATE,REFERENCES')"), {'table':f'{SCHEMA}.{table.name}'}):
                raise MigrationSafetyError('Unexpected beneficiary column privileges.')
        if table.name == 'tracking_alert_decisions':
            privileges = ('SELECT', 'INSERT')
            if connection.scalar(text("SELECT has_table_privilege('stocktracker_app',:table,'UPDATE,DELETE')"), {'table':f'{SCHEMA}.{table.name}'}):
                raise MigrationSafetyError('Application must not rewrite or delete offline alert decisions.')
            for column in table.columns:
                actual = connection.scalar(text("SELECT has_column_privilege('stocktracker_app',:table,:column,'UPDATE')"), {'table':f'{SCHEMA}.{table.name}', 'column':column.name})
                if actual != (column.name == 'subscription_id'):
                    raise MigrationSafetyError('Offline decision column privileges differ from detachment-only policy.')
            if connection.scalar(text("SELECT has_any_column_privilege('stocktracker_app',:table,'REFERENCES')"), {'table':f'{SCHEMA}.{table.name}'}):
                raise MigrationSafetyError('Unexpected offline decision reference privileges.')
        if table.name == 'real_check_jobs':
            from ..real_checks.schema import LIFECYCLE_COLUMNS
            privileges = ('SELECT', 'INSERT')
            if connection.scalar(text("SELECT has_table_privilege('stocktracker_app',:table,'UPDATE,DELETE')"), {'table':f'{SCHEMA}.{table.name}'}):
                raise MigrationSafetyError('Application must not rewrite or delete job request identities.')
            for column in table.columns:
                actual = connection.scalar(text("SELECT has_column_privilege('stocktracker_app',:table,:column,'UPDATE')"), {'table':f'{SCHEMA}.{table.name}','column':column.name})
                if actual != (column.name in LIFECYCLE_COLUMNS):
                    raise MigrationSafetyError('Job lifecycle column privileges differ from the restricted policy.')
            if connection.scalar(text("SELECT has_any_column_privilege('stocktracker_app',:table,'REFERENCES')"), {'table':f'{SCHEMA}.{table.name}'}):
                raise MigrationSafetyError('Application must not gain job reference privileges.')
        if table.name in {'stock_events','email_test_attempts','notification_delivery_attempts','observation_streams','real_check_beneficiaries'} and connection.scalar(text("SELECT has_table_privilege('stocktracker_app',:table,'UPDATE')"),{'table':f'{SCHEMA}.{table.name}'}):
            raise MigrationSafetyError('Application must not update event or test-attempt ledgers.')
        for privilege in privileges:
            if not connection.scalar(text('SELECT has_table_privilege(:role,:table,:privilege)'),{'role':'stocktracker_app','table':f'{SCHEMA}.{table.name}','privilege':privilege}):
                raise MigrationSafetyError('Application table privileges are incomplete.')
        if connection.scalar(text("SELECT has_table_privilege('stocktracker_app',:table,'TRUNCATE,REFERENCES,TRIGGER')"),{'table':f'{SCHEMA}.{table.name}'}):
            raise MigrationSafetyError('Application table privileges exceed intended DML.')
    if connection.scalar(text("SELECT has_table_privilege('stocktracker_app','stocktracker.alembic_version','INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')")):
        raise MigrationSafetyError('Application must not modify migration history.')
    return {'revision':revision,'tables':sorted(tables),'constraints':constraints_count,'indexes_including_unique':indexes_count,'drift':False}


def empty_revision_table(connection) -> bool:
    """Only managed empty version metadata may remain after a test downgrade."""
    try:
        inspector=inspect(connection)
        if set(inspector.get_table_names(schema=SCHEMA))!={'alembic_version'}:return False
        columns=inspector.get_columns('alembic_version',schema=SCHEMA)
        if len(columns)!=1 or columns[0]['name']!='version_num' or columns[0]['nullable'] or not isinstance(columns[0]['type'],String) or columns[0]['type'].length!=32:return False
        pk=inspector.get_pk_constraint('alembic_version',schema=SCHEMA)
        if pk['name']!='alembic_version_pk' or pk['constrained_columns']!=['version_num']:return False
        names=set(connection.scalars(text("SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='stocktracker'")).all())
        return names=={'alembic_version','alembic_version_pk'}
    except Exception:
        return False


def prepare_migration(connection, target: Target) -> None:
    assert_permissions(connection,target)
    if target.purpose!='migration':raise MigrationSafetyError('A migration connection is required.')
    if not connection.scalar(text('SELECT pg_try_advisory_xact_lock(8382745105)')):
        raise MigrationSafetyError('Another migration/check holds the local project lock; retry later.')
    heads=migration_context(connection).get_current_heads()
    if not heads:
        relations=connection.scalar(text("SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='stocktracker'"))
        if relations and not empty_revision_table(connection):raise MigrationSafetyError('Unversioned project objects exist; refusing to stamp or overwrite them.')
    elif len(heads)==1 and heads[0] in REVISION_TABLES:
        verify_schema(connection,revision=heads[0])
    else:
        raise MigrationSafetyError('Unexpected revision; review migration history manually.')


def execute(action: str, target: Target) -> dict:
    engine=build_engine(target.settings)
    try:
        with engine.begin() as connection:
            if action not in {'status','upgrade','check'}:raise MigrationSafetyError('Unsupported migration action.')
            if action=='status':
                assert_permissions(connection,target)
                return {'database':target.database,'role':target.role,'revisions':list(migration_context(connection).get_current_heads())}
            prepare_migration(connection,target)
            if action=='upgrade':command.upgrade(alembic_config(connection=connection,target=target),'head')
            return {'database':target.database,'role':target.role,**verify_schema(connection)}
    finally:
        engine.dispose()


def main(argv=None) -> int:
    parser=argparse.ArgumentParser(description='Explicit local StockTracker migrations; no resets or implicit admin connection.')
    parser.add_argument('action',choices=('status','upgrade','check'))
    parser.add_argument('--target',choices=('dev','test','hosted'),default='dev')
    args=parser.parse_args(argv)
    try:
        target=load_target(args.target,'migration',env_file=ROOT/'.env')
        result=execute(args.action,target)
        print(json.dumps(result,sort_keys=True))
        return 0
    except MigrationSafetyError as error:
        print(str(error),file=__import__('sys').stderr)
        return 1
    except Exception:
        print('Local migration command failed; connection/driver details withheld. No automatic repair attempted.',file=__import__('sys').stderr)
        return 1


if __name__=='__main__':raise SystemExit(main())
