"""Read-only adapters over the authoritative schema and Day 16 inspectors."""
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from sqlalchemy import and_, or_, select, func, text
from sqlalchemy.orm import Session
from ..database import migrations as migrations
from ..database.safety import assert_permissions, DatabaseSafetyError
from ..database.session import build_engine
from ..database.models import (User, UserSettings, UserSubscription, Product,
    StockCheckAttempt, NotificationOutbox, NotificationDeliveryAttempt, TelegramBinding, TelegramLinkChallenge)
from ..auth.models import AuthSession,AuthRateLimit
from ..observations.execution import validate_target
from ..scheduler.service import Scheduler
from ..notification_delivery.ops import inspect_work, plan_retention, ambiguous_work, legacy_unknown_failure
from .configuration import routing_overrides_present


class OperationFailure(RuntimeError):
    def __init__(self, error, code=4):
        self.error=error; self.code=code
        super().__init__('Local operation failed; private details withheld.')


def validate_inspection_target(target):
    try:
        if target.purpose=='application':validate_target(target)
        elif (target.purpose!='migration' or target.name not in {'dev','test'}
              or target.database!={'dev':'stocktracker_v2','test':'stocktracker_v2_test'}[target.name]
              or target.role!='stocktracker_migrator' or target.settings.url.username!=target.role
              or target.settings.url.database!=target.database
              or target.settings.url.host not in {'127.0.0.1','localhost','::1'}):
            raise ValueError()
    except Exception:
        raise OperationFailure('DATABASE_TARGET_REJECTED') from None


@contextmanager
def readonly(target):
    validate_inspection_target(target)
    if routing_overrides_present():raise OperationFailure('CONNECTION_ENVIRONMENT_REJECTED')
    engine=None
    try:
        engine=build_engine(target.settings)
        with engine.connect().execution_options(isolation_level='REPEATABLE READ') as connection:
            with connection.begin():
                connection.exec_driver_sql('SET TRANSACTION READ ONLY')
                connection.exec_driver_sql("SET LOCAL lock_timeout = '2s'")
                connection.exec_driver_sql("SET LOCAL statement_timeout = '10s'")
                assert_permissions(connection,target)
                with Session(bind=connection,autoflush=False,expire_on_commit=False) as session:
                    yield session
    except OperationFailure:raise
    except DatabaseSafetyError:
        raise OperationFailure('DATABASE_SAFETY_REJECTED') from None
    except Exception:
        raise OperationFailure('DATABASE_INSPECTION_UNAVAILABLE') from None
    finally:
        if engine is not None:
            try:engine.dispose()
            except Exception:raise OperationFailure('CONNECTION_CLEANUP_UNCONFIRMED') from None


class ReadonlyView:
    """Adapt existing aggregate inspectors without relaxing delivery mutation guards."""
    def __init__(self,session,now):self.session=session;self.instant=now
    @contextmanager
    def transaction(self,phase):
        if phase not in {'inspect','retention'}:raise OperationFailure('MUTATION_UNAVAILABLE',2)
        yield self.session
    def now(self,session):return self.instant


def database_summary(session,target,schema):
    identity=session.execute(text('SELECT current_database(),current_user,session_user,current_setting(\'server_version\')')).one()
    constraints=session.scalars(text("SELECT conname FROM pg_constraint c JOIN pg_namespace n ON n.oid=c.connamespace WHERE n.nspname='stocktracker' AND c.contype<>'n' AND conrelid<>to_regclass('stocktracker.alembic_version') ORDER BY conname")).all()
    indexes=session.scalars(text("SELECT c.relname FROM pg_index i JOIN pg_class c ON c.oid=i.indexrelid JOIN pg_class t ON t.oid=i.indrelid JOIN pg_namespace n ON n.oid=t.relnamespace WHERE n.nspname='stocktracker' AND t.relname<>'alembic_version' AND NOT i.indisprimary ORDER BY c.relname")).all()
    return {'database':identity[0],'current_role':identity[1],'session_role':identity[2],
        'server_version':identity[3].split()[0], 'revision':schema['revision'],'schema':'stocktracker',
        'tables':schema['tables'],'constraints':schema['constraints'],
        'non_primary_indexes':schema['indexes_including_unique'],
        'constraint_names':constraints,'index_names':indexes,'drift':False,
        'permissions':'RESTRICTED','read_only':session.scalar(text('SHOW transaction_read_only'))=='on',
        'migration_status':'AT_EXPECTED_HEAD','responsiveness':'READ_ONLY_QUERIES_SUCCEEDED'}


def scheduler_summary(session,now):
    s=UserSubscription;u=User;p=Product
    active=and_(u.status=='ACTIVE',s.status=='ACTIVE',s.check_interval_seconds>0,
                func.coalesce(UserSettings.paused,False).is_(False),*Scheduler._supported())
    due=and_(active,s.next_check_at<=now)
    masks={'active_eligible_subscriptions':active,'due_subscriptions':due,
        'future_subscriptions':and_(active,s.next_check_at>now),
        'paused_subscriptions':s.status=='PAUSED',
        'disabled_account_subscriptions':u.status!='ACTIVE'}
    statement=select(*[func.count().filter(mask).label(name) for name,mask in masks.items()],
        func.count(func.distinct(s.product_id)).filter(due).label('distinct_due_products'),
        func.count(func.distinct(s.product_id)).filter(and_(due,p.scheduler_retry_at>now)).label('cooldown_products'),
        func.min(s.next_check_at).filter(due).label('oldest_due')).select_from(s).join(u,u.id==s.user_id).join(p,p.id==s.product_id).outerjoin(UserSettings,UserSettings.user_id==u.id)
    result=dict(session.execute(statement).mappings().one())
    oldest=result.pop('oldest_due')
    result.update({'oldest_overdue_seconds':max(0,int((now-oldest).total_seconds())) if oldest else None,
        'globally_paused_accounts':session.scalar(select(func.count()).select_from(UserSettings).where(UserSettings.paused.is_(True))),
        'maximum_persisted_fairness_turn':session.scalar(select(func.max(u.scheduler_turn))) or 0,
        'last_saved_observation_at':None,'worker_liveness':'UNKNOWN','provider':'MOCK_ONLY'})
    last=session.scalar(select(func.max(StockCheckAttempt.check_completed_at)))
    result['last_saved_observation_at']=last.isoformat() if last else None
    result['activity_evidence_is_heartbeat']=False
    return result


def uncertain_work(now):
    job=NotificationOutbox
    expired_started=and_(job.notification_type=='RESTOCK',job.channel.in_(['EMAIL','TELEGRAM']),
        job.claim_digest.is_not(None),job.lease_expires_at<=now,job.dispatch_started_at.is_not(None))
    return or_(ambiguous_work(),legacy_unknown_failure(),expired_started)


def notification_summary(session,now):
    view=ReadonlyView(session,now);job=NotificationOutbox
    scoped=and_(job.notification_type=='RESTOCK',job.channel.in_(['EMAIL','TELEGRAM']))
    leased=and_(job.claim_digest.is_not(None),job.lease_expires_at<=now)
    started=and_(leased,job.dispatch_started_at.is_not(None))
    review=uncertain_work(now)
    masks={'expired_pre_dispatch':and_(leased,job.dispatch_started_at.is_(None)),
        'expired_started_uncertain':started,'ambiguity_review_work':review,
        'due_unclaimed':and_(job.state.in_(['PENDING','RETRY']),job.claim_digest.is_(None),job.available_at<=now)}
    counts=dict(session.execute(select(*[func.count().filter(mask).label(key) for key,mask in masks.items()]).where(scoped)).mappings().one())
    counts.update({'channels':{channel:inspect_work(view,channel=channel)['counts'] for channel in ('EMAIL','TELEGRAM')},
        'internal_history':session.scalar(select(func.count()).select_from(job).where(job.channel=='INTERNAL')),
        'worker_liveness':'UNKNOWN','processing':'LOCAL_TEST_ONLY','external_delivery':'DISABLED',
        'inspection_dispatches':0,'safe_to_retry_started_expiry':False})
    return counts


def retention_summary(session,now,days):
    result=plan_retention(ReadonlyView(session,now),days=days)
    result['unresolved_ambiguities_retained']=session.scalar(select(func.count()).select_from(NotificationOutbox).where(uncertain_work(now)))
    count=lambda model,*conditions:session.scalar(select(func.count()).select_from(model).where(*conditions))
    result['state_inventory']={
        'expired_sessions':count(AuthSession,AuthSession.expires_at<=now),
        'revoked_sessions':count(AuthSession,AuthSession.revoked_at.is_not(None)),
        'expired_rate_windows':count(AuthRateLimit,AuthRateLimit.window_started_at<=now-timedelta(seconds=900)),
        'disabled_accounts':count(User,User.status=='DISABLED'),
        'revoked_bindings':count(TelegramBinding,TelegramBinding.revoked_at.is_not(None)),
        'expired_challenges':count(TelegramLinkChallenge,TelegramLinkChallenge.expires_at<=now),
        'expired_leases':count(NotificationOutbox,NotificationOutbox.claim_digest.is_not(None),NotificationOutbox.lease_expires_at<=now)}
    # Catalog estimates are not exact row counts. Exact aggregate planners have a
    # statement timeout; no per-record payload is materialized or returned.
    storage=session.execute(text("SELECT c.relname AS table_name, pg_total_relation_size(c.oid) AS bytes, CASE WHEN c.reltuples<0 THEN NULL ELSE c.reltuples::bigint END AS estimated_rows FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='stocktracker' AND c.relkind='r' AND c.relname=ANY(:tables) ORDER BY c.relname"),{'tables':sorted(migrations.TABLES)}).mappings().all()
    result['storage']=[dict(row) for row in storage]
    result['growth_rate']='NOT_MEASURED'
    result['future_deletion_policy']='NOT_IMPLEMENTED'
    result['preserve_deactivated_accounts']=True
    return result


def inspect_target(target,action,*,days=30,now=None):
    if action not in {'status','database','scheduler','notifications','retention'}:
        raise OperationFailure('INVALID_ARGUMENTS',2)
    if target.purpose!='application' and action!='database':raise OperationFailure('DATABASE_TARGET_REJECTED')
    with readonly(target) as session:
        try:schema=migrations.verify_schema(session.connection())
        except DatabaseSafetyError:raise OperationFailure('SCHEMA_NOT_READY',5) from None
        instant=now if now is not None else session.scalar(select(func.clock_timestamp()))
        if instant.utcoffset() is None:raise OperationFailure('INVALID_CLOCK',2)
        if action=='database':return database_summary(session,target,schema)
        if action=='scheduler':return scheduler_summary(session,instant)
        if action=='notifications':return notification_summary(session,instant)
        if action=='retention':return retention_summary(session,instant,days)
        return {'database':database_summary(session,target,schema),
            'fastapi_process_liveness':'UNKNOWN','scheduler':scheduler_summary(session,instant),
            'notifications':notification_summary(session,instant),'external_provider':'DISABLED',
            'external_delivery':'DISABLED','production_readiness':'NOT_ASSESSED'}
