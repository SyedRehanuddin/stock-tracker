"""Real persistence/constraints on the dedicated test database, never development."""
from datetime import UTC,datetime,timedelta,timezone
from uuid import uuid4

import pytest
from sqlalchemy import delete,select,text
from sqlalchemy.exc import IntegrityError,ProgrammingError

from backend.app.database import migrations as m
from backend.app.database.models import (
    Availability,ErrorCode,User,Product,UserSubscription,UserSettings,StockCheckAttempt,NotificationOutbox,
    DeliveryState,NotificationMode,
)
from backend.app.database.session import build_session_factory,session_scope

pytestmark=pytest.mark.db_integration
NOW=datetime(2026,10,17,12,tzinfo=UTC)


def rejected(session,sql,parameters,sqlstate):
    with pytest.raises(IntegrityError) as error:
        with session.begin_nested():session.execute(text(sql),parameters)
    assert error.value.orig.sqlstate==sqlstate
    assert session.scalar(text('SELECT 1'))==1


def test_insert_read_accounts_products_subscriptions_and_update_settings(db_session,graph):
    user,product,subscription,settings=graph
    uid,pid,sid=user.id,product.id,subscription.id
    settings.paused=True
    settings.notification_mode=NotificationMode.EVERY_CHECK
    settings.default_check_interval_seconds=1200
    db_session.commit()  # Savepoint release only; fixture outer rollback remains.
    db_session.expire_all()
    assert db_session.get(User,uid).email.endswith('@example.invalid')
    stored=db_session.get(Product,pid)
    assert stored.simulated is True and stored.namespace=='mock'
    assert stored.display_name.startswith('[SIMULATED]')
    assert db_session.get(UserSubscription,sid).user_id==uid
    assert db_session.get(UserSettings,uid).paused is True
    assert db_session.get(UserSettings,uid).default_check_interval_seconds==1200


@pytest.mark.parametrize('availability',[Availability.AVAILABLE,Availability.UNAVAILABLE,Availability.UNKNOWN])
def test_all_provider_states_round_trip_without_conflating_errors(db_session,graph,availability):
    _,product,_,_=graph
    unknown=availability==Availability.UNKNOWN
    result=StockCheckAttempt(product=product,provider_id='mock-stock',simulated=True,
        availability=availability,check_started_at=NOW,check_completed_at=NOW+timedelta(seconds=2),
        observed_at=None if unknown else NOW-timedelta(seconds=3),
        error_code=ErrorCode.TIMEOUT if unknown else None,
        error_details='[SIMULATED] Timeout' if unknown else None,retryable=unknown)
    db_session.add(result);db_session.flush();rid=result.id
    db_session.expire_all()
    stored=db_session.get(StockCheckAttempt,rid)
    assert stored.availability==availability and stored.simulated is True
    assert (stored.error_code is not None)==unknown
    assert (stored.observed_at is None)==unknown


def test_utc_timestamp_round_trip_preserves_source_and_check_times(db_session,graph):
    _,product,_,_=graph
    local=datetime(2026,10,17,18,0,tzinfo=timezone(timedelta(hours=5,minutes=30)))
    attempt=StockCheckAttempt(product=product,provider_id='mock-stock',simulated=True,
        availability=Availability.AVAILABLE,check_started_at=local,check_completed_at=local+timedelta(seconds=2),observed_at=local-timedelta(minutes=1))
    db_session.add(attempt);db_session.flush();db_session.refresh(attempt)
    assert attempt.check_started_at==datetime(2026,10,17,12,30,tzinfo=UTC)
    assert attempt.check_started_at.utcoffset()==timedelta(0)
    assert attempt.observed_at==datetime(2026,10,17,12,29,tzinfo=UTC)
    assert attempt.observed_at!=attempt.check_completed_at


def test_pending_outbox_is_not_delivered_and_can_record_acknowledgement(db_session,graph):
    _,_,subscription,_=graph
    notice=NotificationOutbox(subscription=subscription,event_key='SIM-'+uuid4().hex)
    db_session.add(notice);db_session.flush();db_session.refresh(notice)
    assert notice.state==DeliveryState.PENDING and notice.delivered_at is None
    assert notice.attempt_count==0 and notice.last_attempted_at is None
    instant=notice.created_at+timedelta(seconds=1)
    notice.state=DeliveryState.DELIVERED
    notice.attempt_count=1;notice.last_attempted_at=instant;notice.delivered_at=instant
    db_session.flush();db_session.refresh(notice)
    assert notice.state==DeliveryState.DELIVERED and notice.delivered_at==instant


@pytest.mark.parametrize('context',[{}, {'seller_id':'SIM-SELLER','delivery_region':'SIM-ZONE','condition':'new'}])
def test_duplicate_exact_product_context_is_rejected_including_nulls(db_session,graph,context):
    _,product,_,_=graph
    # Use a fresh identity to keep the original graph separate from this pair.
    identity='SIM-'+uuid4().hex.upper()
    first=Product(namespace='mock',external_id=identity,display_name='[SIMULATED] First',simulated=True,**context)
    db_session.add(first);db_session.flush()
    with pytest.raises(IntegrityError) as error:
        with db_session.begin_nested():
            db_session.add(Product(namespace='mock',external_id=identity,display_name='[SIMULATED] Duplicate',simulated=True,**context))
            db_session.flush()
    assert error.value.orig.sqlstate=='23505'
    db_session.add(Product(namespace='mock',external_id=identity,display_name='[SIMULATED] Other Context',simulated=True,seller_id='SIM-OTHER'))
    db_session.flush()


def test_duplicate_subscription_and_email_are_rejected(db_session,graph):
    user,product,subscription,_=graph
    rejected(db_session,'INSERT INTO stocktracker.user_subscriptions (id,user_id,product_id) VALUES (:id,:user,:product)',{'id':uuid4(),'user':user.id,'product':product.id},'23505')
    rejected(db_session,'INSERT INTO stocktracker.users (id,email) VALUES (:id,:email)',{'id':uuid4(),'email':user.email},'23505')


def test_duplicate_outbox_event_key_is_rejected(db_session,graph):
    _,_,subscription,_=graph
    key='SIM-'+uuid4().hex
    db_session.add(NotificationOutbox(subscription=subscription,event_key=key));db_session.flush()
    rejected(db_session,'INSERT INTO stocktracker.notification_outbox (id,subscription_id,event_key) VALUES (:id,:subscription,:key)',{'id':uuid4(),'subscription':subscription.id,'key':key},'23505')


def test_foreign_key_prevents_missing_users_and_product_simulation_mismatch(db_session,graph):
    _,product,_,_=graph
    rejected(db_session,'INSERT INTO stocktracker.user_subscriptions (id,user_id,product_id) VALUES (:id,:user,:product)',{'id':uuid4(),'user':uuid4(),'product':product.id},'23503')
    rejected(db_session,"INSERT INTO stocktracker.stock_check_attempts (id,product_id,simulated,provider_id,availability,check_started_at,check_completed_at,observed_at) VALUES (:id,:product,false,'other-provider','AVAILABLE',:now,:now,:now)",{'id':uuid4(),'product':product.id,'now':NOW},'23503')


@pytest.mark.parametrize('state,observed,error,started,completed',[
    ('UNKNOWN',None,None,NOW,NOW),
    ('UNAVAILABLE',None,None,NOW,NOW),
    ('UNAVAILABLE',NOW,'TIMEOUT',NOW,NOW),
    ('AVAILABLE',NOW,None,NOW,NOW-timedelta(seconds=1)),
    ('AVAILABLE',NOW+timedelta(seconds=1),None,NOW,NOW),
    ('INVALID',NOW,None,NOW,NOW),  # Fits VARCHAR(11), so PostgreSQL reaches the enum CHECK.
])
def test_stock_check_constraints_reject_invalid_or_failed_unavailable(db_session,graph,state,observed,error,started,completed):
    _,product,_,_=graph
    rejected(db_session,"INSERT INTO stocktracker.stock_check_attempts (id,product_id,simulated,provider_id,availability,check_started_at,check_completed_at,observed_at,error_code) VALUES (:id,:product,true,'mock-stock',:state,:started,:completed,:observed,:error)",{'id':uuid4(),'product':product.id,'state':state,'started':started,'completed':completed,'observed':observed,'error':error},'23514')


@pytest.mark.parametrize('state,count,last,ack',[
    ('DELIVERED',0,None,None),
    ('PENDING',1,NOW,NOW),
    ('RETRY',1,None,None),
    ('PENDING',-1,None,None),
    ('SENT',0,None,None),
    ('DELIVERED',1,NOW,NOW-timedelta(seconds=1)),
])
def test_notification_state_and_acknowledgement_constraints(db_session,graph,state,count,last,ack):
    _,_,subscription,_=graph
    rejected(db_session,'INSERT INTO stocktracker.notification_outbox (id,subscription_id,event_key,state,attempt_count,last_attempted_at,delivered_at,created_at) VALUES (:id,:subscription,:key,:state,:count,:last,:ack,:created)',{'id':uuid4(),'subscription':subscription.id,'key':'SIM-'+uuid4().hex,'state':state,'count':count,'last':last,'ack':ack,'created':NOW-timedelta(seconds=10)},'23514')


@pytest.mark.parametrize('statement,extra',[
    ('UPDATE stocktracker.users SET email=:value WHERE id=:id',{'value':' Unnormalized@Example.Invalid '}),
    ('UPDATE stocktracker.user_settings SET default_check_interval_seconds=0 WHERE user_id=:id',{}),
    ('UPDATE stocktracker.user_subscriptions SET check_interval_seconds=-1 WHERE user_id=:id',{}),
])
def test_normalization_and_positive_interval_checks(db_session,graph,statement,extra):
    user,_,_,_=graph
    rejected(db_session,statement,{'id':user.id,**extra},'23514')


@pytest.mark.parametrize('table',['users','products','user_subscriptions'])
def test_restrictive_foreign_keys_prevent_destructive_parent_deletion(db_session,graph,table):
    user,product,subscription,_=graph
    db_session.add(NotificationOutbox(subscription=subscription,event_key='SIM-'+uuid4().hex));db_session.flush()
    identifier={'users':user.id,'products':product.id,'user_subscriptions':subscription.id}[table]
    rejected(db_session,f'DELETE FROM stocktracker.{table} WHERE id=:id',{'id':identifier},'23001')  # RESTRICT violation, distinct from a missing-reference FK violation.


def test_true_commit_and_rollback_across_independent_connections(databases):
    committed_id,rolled_back_id=uuid4(),uuid4()
    factory=build_session_factory(databases.application)
    try:
        with session_scope(factory) as session:
            m.assert_identity(session.connection(),databases.app_target)
            session.add(User(id=committed_id,email=f'sim-commit-{committed_id}@example.invalid'))
        with databases.application.connect() as connection:
            m.assert_identity(connection,databases.app_target)
            assert connection.scalar(select(User.id).where(User.id==committed_id))==committed_id
        with pytest.raises(ValueError):
            with session_scope(factory) as session:
                m.assert_identity(session.connection(),databases.app_target)
                session.add(User(id=rolled_back_id,email=f'sim-rollback-{rolled_back_id}@example.invalid'))
                session.flush()
                raise ValueError('Simulated business failure')
        with databases.application.connect() as connection:
            m.assert_identity(connection,databases.app_target)
            assert connection.scalar(select(User.id).where(User.id==rolled_back_id)) is None
    finally:
        with databases.application.begin() as connection:
            m.assert_identity(connection,databases.app_target)
            connection.execute(delete(User).where(User.id.in_([committed_id,rolled_back_id])))


def test_app_role_cannot_create_tables_or_modify_migration_history(databases):
    with databases.application.connect() as connection:
        m.assert_permissions(connection,databases.app_target)
        connection.rollback()
        for statement in ('CREATE TABLE stocktracker.sim_forbidden (id integer)',"UPDATE stocktracker.alembic_version SET version_num=version_num"):
            with connection.begin():
                m.assert_identity(connection,databases.app_target)
                with pytest.raises(ProgrammingError) as error:
                    with connection.begin_nested():connection.exec_driver_sql(statement)
                assert error.value.orig.sqlstate=='42501'


def test_repeat_upgrade_is_safe_and_schema_has_no_drift(databases):
    first=m.execute('upgrade',databases.migration_target)
    second=m.execute('upgrade',databases.migration_target)
    assert first['revision']==second['revision']=='20261226_0037'
    assert first['tables']==second['tables']
    assert second['drift'] is False


def test_check_expression_drift_is_detected_without_repair(databases):
    with databases.migration.begin() as connection:
        m.assert_identity(connection,databases.migration_target)
        # All DDL is confined to the authenticated test DB and rolled back.
        with connection.begin_nested() as savepoint:
            connection.exec_driver_sql('ALTER TABLE stocktracker.user_settings DROP CONSTRAINT ck_user_settings_interval')
            connection.exec_driver_sql('ALTER TABLE stocktracker.user_settings ADD CONSTRAINT ck_user_settings_interval CHECK (default_check_interval_seconds > 100)')
            with pytest.raises(m.MigrationSafetyError):m.verify_schema(connection)
            savepoint.rollback()
        assert m.verify_schema(connection)['drift'] is False


def test_new_label_constraint_drift_is_detected_and_rolled_back(databases):
    with databases.migration.connect() as c:
        transaction=c.begin()
        try:
            m.assert_identity(c,databases.migration_target)
            c.execute(text('ALTER TABLE stocktracker.user_subscriptions DROP CONSTRAINT ck_user_subscriptions_label'))
            with pytest.raises(m.MigrationSafetyError):m.verify_schema(c)
        finally:transaction.rollback()
    with databases.application.connect() as c:
        m.assert_identity(c,databases.app_target)
        assert m.verify_schema(c)['revision']=='20261226_0037'


@pytest.mark.parametrize('privilege',['INSERT','UPDATE','REFERENCES'])
def test_column_level_entitlement_write_drift_is_detected_and_rolled_back(databases,privilege):
    with databases.migration.connect() as connection:
        transaction=connection.begin()
        try:
            m.assert_permissions(connection,databases.migration_target)
            connection.execute(text('GRANT '+privilege+' (cap) ON stocktracker.provider_quota_windows TO stocktracker_app'))
            with pytest.raises(m.MigrationSafetyError,match='column-level quota entitlement'):
                m.verify_schema(connection)
        finally:transaction.rollback()
    with databases.application.connect() as connection:assert m.verify_schema(connection)['drift'] is False


def test_connections_return_to_pool_after_session_scope(databases):
    factory=build_session_factory(databases.application)
    before=databases.application.pool.checkedout()
    with session_scope(factory) as session:
        m.assert_identity(session.connection(),databases.app_target)
        assert session.scalar(text('SELECT 1'))==1
    assert databases.application.pool.checkedout()==before
