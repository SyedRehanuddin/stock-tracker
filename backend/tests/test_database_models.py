"""Offline ORM/DDL declarations; not PostgreSQL constraint enforcement tests."""
from datetime import UTC,datetime,timedelta,timezone
from uuid import UUID,uuid4
import os
from pathlib import Path
import subprocess
import sys
import textwrap

import pytest
from sqlalchemy import CheckConstraint,UniqueConstraint,Uuid
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import configure_mappers
from sqlalchemy.schema import CreateIndex,CreateTable

from backend.app.database.base import Base,UTCDateTime
from backend.app.database.models import (
    User,Product,UserSubscription,StockCheckAttempt,NotificationOutbox,UserSettings,
)
from backend.app.providers import Availability,ErrorCode,ProductIdentity,OfferContext

MODELS=(User,Product,UserSubscription,StockCheckAttempt,NotificationOutbox,UserSettings)


def test_six_tables_are_in_explicit_project_schema_and_relationships_configure():
    configure_mappers()
    assert {model.__table__.fullname for model in MODELS}=={
        'stocktracker.users','stocktracker.products','stocktracker.user_subscriptions',
        'stocktracker.stock_check_attempts','stocktracker.notification_outbox','stocktracker.user_settings',
    }
    user=User(email='fictional@example.invalid')
    product=Product(namespace='mock',external_id='SIM-TEST',display_name='[SIMULATED] Test',simulated=True)
    subscription=UserSubscription(user=user,product=product)
    settings=UserSettings(user=user)
    notice=NotificationOutbox(subscription=subscription,event_key='SIM-EVENT')
    assert user.subscriptions==[subscription]
    assert product.subscriptions==[subscription]
    assert user.settings is settings
    assert notice.subscription.user is user


@pytest.mark.parametrize('model',MODELS)
def test_models_use_uuid_primary_keys_and_compile_postgresql_ddl(model):
    table=model.__table__
    primary=list(table.primary_key.columns)
    assert len(primary)==1 and isinstance(primary[0].type,Uuid)
    if model is not UserSettings:
        assert isinstance(primary[0].default.arg(None),UUID)
        assert primary[0].default.arg(None)!=primary[0].default.arg(None)
    ddl=str(CreateTable(table).compile(dialect=postgresql.dialect()))
    assert 'CREATE TABLE stocktracker.' in ddl
    assert 'UUID NOT NULL' in ddl
    for index in table.indexes:
        assert str(CreateIndex(index).compile(dialect=postgresql.dialect()))


def test_product_identity_uniqueness_handles_null_optional_context():
    unique=next(c for c in Product.__table__.constraints if isinstance(c,UniqueConstraint) and c.name=='uq_products_identity_context')
    assert list(unique.columns.keys())==['namespace','external_id','seller_id','delivery_region','condition']
    ddl=str(CreateTable(Product.__table__).compile(dialect=postgresql.dialect()))
    assert 'UNIQUE NULLS NOT DISTINCT (namespace, external_id, seller_id, delivery_region, condition)' in ddl
    for name in ('seller_id','delivery_region','condition'):
        assert Product.__table__.c[name].nullable


def test_duplicate_subscriptions_and_outbox_events_have_unique_keys():
    sub_keys=[list(c.columns.keys()) for c in UserSubscription.__table__.constraints if isinstance(c,UniqueConstraint)]
    outbox_keys=[list(c.columns.keys()) for c in NotificationOutbox.__table__.constraints if isinstance(c,UniqueConstraint)]
    assert ['user_id','product_id'] in sub_keys
    assert ['event_key'] in outbox_keys
    assert UserSettings.__table__.c.user_id.primary_key


def test_foreign_keys_are_restrictive_and_attempt_simulation_matches_product():
    for model in MODELS:
        for fk in model.__table__.foreign_keys:
            assert fk.ondelete=='RESTRICT'
    references={fk.target_fullname for fk in UserSubscription.__table__.foreign_keys}
    assert references=={'stocktracker.users.id','stocktracker.products.id'}
    composite=next(c for c in StockCheckAttempt.__table__.foreign_key_constraints
                   if str(c.name)=='fk_stock_check_attempts_product_simulated')
    assert list(composite.columns.keys())==['product_id','simulated']
    assert {f.target_fullname for f in composite.elements}=={'stocktracker.products.id','stocktracker.products.simulated'}
    for model in MODELS:
        for rel in model.__mapper__.relationships:
            assert not rel.cascade.delete and not rel.cascade.delete_orphan


@pytest.mark.parametrize('model,required',[
    (User,['id','email','status','role','created_at','updated_at']),
    (Product,['id','namespace','external_id','display_name','simulated','created_at']),
    (UserSubscription,['id','user_id','product_id','status','check_interval_seconds','next_check_at','created_at','updated_at']),
    (StockCheckAttempt,['id','product_id','provider_id','availability','simulated','check_started_at','check_completed_at']),
    (NotificationOutbox,['id','subscription_id','event_key','notification_type','channel','state','attempt_count','created_at','available_at']),
    (UserSettings,['user_id','notifications_enabled','email_enabled','telegram_enabled','default_check_interval_seconds','paused','created_at','updated_at']),
])
def test_required_fields_are_not_nullable(model,required):
    for name in required:
        if model is NotificationOutbox and name=='subscription_id':assert model.__table__.c[name].nullable is True
        else:assert model.__table__.c[name].nullable is False


def test_utc_type_rejects_naive_values_and_preserves_instants():
    datatype=UTCDateTime()
    offset=timezone(timedelta(hours=5,minutes=30))
    local=datetime(2026,10,17,18,0,tzinfo=offset)
    assert datatype.process_bind_param(local,None)==datetime(2026,10,17,12,30,tzinfo=UTC)
    assert datatype.process_result_value(local,None).tzinfo is UTC
    assert datatype.process_bind_param(None,None) is None
    for value in (datetime(2026,10,17), '2026-10-17'):
        with pytest.raises(ValueError): datatype.process_bind_param(value,None)
    with pytest.raises(ValueError): datatype.process_result_value(datetime(2026,10,17),None)
    for model in MODELS:
        for column in model.__table__.columns:
            if column.name.endswith('_at'):
                assert isinstance(column.type,UTCDateTime)
                assert column.type.impl.timezone


def test_provider_enums_preserve_values_and_reject_unknown_strings():
    availability=StockCheckAttempt.__table__.c.availability.type
    errors=StockCheckAttempt.__table__.c.error_code.type
    assert availability.enum_class is Availability
    assert errors.enum_class is ErrorCode
    assert set(availability.enums)=={'AVAILABLE','UNAVAILABLE','UNKNOWN'}
    binder=availability.bind_processor(postgresql.dialect())
    with pytest.raises(LookupError): binder('OUT_OF_STOCK')


def test_stock_and_delivery_consistency_constraints_compile_without_null_loopholes():
    checks={c.name:str(c.sqltext) for c in StockCheckAttempt.__table__.constraints if isinstance(c,CheckConstraint)}
    assert 'ck_stock_check_attempts_outcome' in checks
    assert 'error_code IS NOT NULL' in checks['ck_stock_check_attempts_outcome']
    assert 'observed_at IS NOT NULL' in checks['ck_stock_check_attempts_outcome']
    outbox={c.name:str(c.sqltext) for c in NotificationOutbox.__table__.constraints if isinstance(c,CheckConstraint)}
    assert 'delivered_at IS NOT NULL' in outbox['ck_notification_outbox_acknowledgement']
    assert 'last_attempted_at IS NOT NULL' in outbox['ck_notification_outbox_attempt_history']
    assert 'attempt_count >= 0' in outbox['ck_notification_outbox_attempt_count']


def test_due_work_indexes_preserve_fair_scheduler_and_retry_order():
    subscriptions={tuple(c.name for c in i.columns) for i in UserSubscription.__table__.indexes}
    outbox={tuple(c.name for c in i.columns) for i in NotificationOutbox.__table__.indexes}
    assert ('status','next_check_at','id') in subscriptions
    assert ('state','available_at','id') in outbox


def test_product_and_account_fields_normalize_without_conflating_contexts():
    product=Product(namespace=' MOCK ',external_id=' SIM-X ',seller_id=' SIM-SELLER ',delivery_region=' SIM-REGION ',condition=' new ')
    assert product.namespace=='mock' and product.external_id=='SIM-X'
    assert product.seller_id=='SIM-SELLER' and product.delivery_region=='SIM-REGION'
    assert User(email=' Fictional@Example.Invalid ').email=='fictional@example.invalid'
    with pytest.raises(ValueError): Product(namespace=' ')
    with pytest.raises(ValueError): Product(seller_id=' ')
    with pytest.raises(ValueError): User(email=' ')


def test_importing_providers_and_database_declarations_never_opens_connection():
    root=Path(__file__).resolve().parents[2]
    code=textwrap.dedent("""\
        import socket
        from unittest.mock import patch
        def denied(*args,**kwargs): raise AssertionError('Unexpected I/O')
        with patch('socket.socket',denied), patch('socket.getaddrinfo',denied):
            import backend.app.providers
            from backend.app.database.models import Product
            import backend.app.database.session
            assert Product.__table__.name=='products'
        print('No import-time connection')
    """)
    env={k:v for k,v in os.environ.items() if k.upper() in {'SYSTEMROOT','WINDIR','PATH','TEMP','TMP'}}
    result=subprocess.run([sys.executable,'-B','-c',code],cwd=root,env=env,capture_output=True,text=True,timeout=15)
    assert result.returncode==0,result.stdout+result.stderr
    assert 'No import-time connection' in result.stdout
