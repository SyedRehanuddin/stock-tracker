"""Frozen historical table expectations for columns changed after Day 6.

Other declarations are unchanged. Never infer the old subscription shape by
removing arbitrary drift from a real database; this is metadata only.
"""
from sqlalchemy import (Table,Column,Uuid,String,Integer,BigInteger,Numeric,DateTime,Enum,CheckConstraint,
                        ForeignKey,ForeignKeyConstraint,Boolean,false,UniqueConstraint,Index,func,text)


def subscription_before_labels(metadata):
    return Table('user_subscriptions',metadata,
        Column('user_id',Uuid(),ForeignKey('stocktracker.users.id',ondelete='RESTRICT'),nullable=False),
        Column('product_id',Uuid(),ForeignKey('stocktracker.products.id',ondelete='RESTRICT'),nullable=False),
        Column('status',Enum('ACTIVE','PAUSED',name='subscription_status',native_enum=False,create_constraint=True),server_default='ACTIVE',nullable=False),
        Column('check_interval_seconds',Integer(),server_default='900',nullable=False),
        Column('next_check_at',DateTime(timezone=True),server_default=func.now(),nullable=False),
        Column('id',Uuid(),primary_key=True,nullable=False),
        Column('updated_at',DateTime(timezone=True),server_default=func.now(),nullable=False),
        Column('created_at',DateTime(timezone=True),server_default=func.now(),nullable=False),
        CheckConstraint('check_interval_seconds > 0',name='interval'),
        UniqueConstraint('user_id','product_id',name='uq_user_subscriptions_user_product'),
        Index('ix_user_subscriptions_due','status','next_check_at','id'),
        Index('ix_user_subscriptions_product','product_id'),schema='stocktracker')


def attempts_before_progression(metadata):
    return Table('stock_check_attempts',metadata,
        Column('product_id',Uuid(),nullable=False),
        Column('simulated',Boolean(),nullable=False),
        Column('provider_id',String(64),nullable=False),
        Column('availability',Enum('AVAILABLE','UNAVAILABLE','UNKNOWN',name='availability',native_enum=False,create_constraint=True),nullable=False),
        Column('check_started_at',DateTime(timezone=True),nullable=False),
        Column('check_completed_at',DateTime(timezone=True),nullable=False),
        Column('observed_at',DateTime(timezone=True),nullable=True),
        Column('error_code',Enum('INVALID_IDENTIFIER','UNSUPPORTED_IDENTIFIER','PRODUCT_NOT_FOUND','TIMEOUT','TEMPORARY_FAILURE','INVALID_DATA','IDENTITY_MISMATCH','UNKNOWN_AVAILABILITY','STALE_OBSERVATION',name='provider_error_code',native_enum=False,create_constraint=True),nullable=True),
        Column('error_details',String(512),nullable=True),
        Column('retryable',Boolean(),nullable=False,server_default=false()),
        Column('id',Uuid(),primary_key=True,nullable=False),
        CheckConstraint("(availability = 'UNKNOWN' AND error_code IS NOT NULL) OR (availability IN ('AVAILABLE','UNAVAILABLE') AND error_code IS NULL AND error_details IS NULL AND observed_at IS NOT NULL AND NOT retryable)",name='outcome'),
        CheckConstraint("provider_id <> 'mock-stock' OR simulated",name='mock_is_simulated'),
        CheckConstraint('check_completed_at >= check_started_at',name='check_order'),
        CheckConstraint('length(btrim(provider_id)) > 0',name='provider'),
        CheckConstraint('observed_at IS NULL OR observed_at <= check_completed_at',name='observation_order'),
        ForeignKeyConstraint(['product_id','simulated'],['stocktracker.products.id','stocktracker.products.simulated'],ondelete='RESTRICT',name='fk_stock_check_attempts_product_simulated'),
        Index('ix_stock_check_attempts_product_time','product_id','check_started_at','id'),schema='stocktracker')


def users_before_scheduler(metadata):
    return Table('users',metadata,
        Column('email',String(320),nullable=False),
        Column('status',Enum('ACTIVE','DISABLED',name='account_status',native_enum=False,create_constraint=True),server_default='ACTIVE',nullable=False),
        Column('role',Enum('MEMBER','ADMIN',name='account_role',native_enum=False,create_constraint=True),server_default='MEMBER',nullable=False),
        Column('id',Uuid(),primary_key=True,nullable=False),
        Column('updated_at',DateTime(timezone=True),server_default=func.now(),nullable=False),
        Column('created_at',DateTime(timezone=True),server_default=func.now(),nullable=False),
        UniqueConstraint('email',name='uq_users_email'),
        CheckConstraint('email = lower(btrim(email)) AND length(email) > 0',name='normalized_email'),schema='stocktracker')


def products_before_scheduler(metadata):
    return Table('products',metadata,
        Column('namespace',String(64),nullable=False),Column('external_id',String(256),nullable=False),
        Column('seller_id',String(256),nullable=True),Column('delivery_region',String(256),nullable=True),
        Column('condition',String(64),nullable=True),Column('display_name',String(512),nullable=False),
        Column('simulated',Boolean(),nullable=False),Column('id',Uuid(),primary_key=True,nullable=False),
        Column('created_at',DateTime(timezone=True),server_default=func.now(),nullable=False),
        UniqueConstraint('namespace','external_id','seller_id','delivery_region','condition',name='uq_products_identity_context',postgresql_nulls_not_distinct=True),
        UniqueConstraint('id','simulated',name='uq_products_id_simulated'),
        CheckConstraint('namespace = lower(btrim(namespace)) AND length(namespace) > 0',name='namespace'),
        CheckConstraint('external_id = btrim(external_id) AND length(external_id) > 0',name='external_id'),
        CheckConstraint('length(btrim(display_name)) > 0',name='display_name'),
        CheckConstraint("namespace <> 'mock' OR simulated",name='mock_is_simulated'),
        *(CheckConstraint(f"{field} IS NULL OR ({field} = btrim({field}) AND length({field}) > 0)",name=field) for field in ('seller_id','delivery_region','condition')),schema='stocktracker')


def attempts_before_events(metadata):
    # Exact Day 8/9 attempt shape; no dependence on current ORM declarations.
    table=attempts_before_progression(metadata)
    table.append_column(Column('mock_sequence',BigInteger(),nullable=True))
    table.append_column(Column('price_amount',Numeric(),nullable=True))
    table.append_column(Column('price_currency',String(3),nullable=True))
    table.append_constraint(CheckConstraint("mock_sequence IS NULL OR (mock_sequence > 0 AND provider_id = 'mock-stock' AND simulated)",name='mock_sequence'))
    table.append_constraint(CheckConstraint("(price_amount IS NULL AND price_currency IS NULL) OR (price_amount IS NOT NULL AND price_currency IS NOT NULL AND price_amount >= 0 AND price_amount::text NOT IN ('NaN','Infinity','-Infinity') AND price_currency ~ '^[A-Z]{3}$' AND availability IN ('AVAILABLE','UNAVAILABLE'))",name='price'))
    Index('uq_stock_check_attempts_product_sequence',table.c.product_id,table.c.mock_sequence.desc().nulls_last(),unique=True)
    return table


def products_before_tracking(metadata):
    table = products_before_scheduler(metadata)
    table.append_column(Column('scheduler_failures', Integer(), nullable=False, server_default='0'))
    table.append_column(Column('scheduler_retry_at', DateTime(timezone=True), nullable=True))
    table.append_constraint(CheckConstraint('scheduler_failures BETWEEN 0 AND 6 AND ((scheduler_failures = 0 AND scheduler_retry_at IS NULL) OR (scheduler_failures > 0 AND scheduler_retry_at IS NOT NULL))', name='scheduler_retry'))
    return table


def attempts_before_tracking(metadata):
    table = attempts_before_events(metadata)
    table.append_constraint(UniqueConstraint('id','product_id','simulated','mock_sequence', name='uq_stock_check_attempts_event_reference'))
    return table


def subscription_before_notifications(metadata,*,label=True):
    table=subscription_before_labels(metadata)
    if label:
        table.append_column(Column('label',String(120),nullable=True))
        table.append_constraint(CheckConstraint("label IS NULL OR (length(label) BETWEEN 1 AND 120 AND label = btrim(label) AND label !~ '[[:cntrl:]]')",name='label'))
    return table


def events_before_notifications(metadata):
    return Table('stock_events',metadata,
        Column('id',Uuid(),primary_key=True,nullable=False),
        Column('product_id',Uuid(),nullable=False),
        Column('event_type',Enum('RESTOCK',name='stock_event_type',native_enum=False,create_constraint=True),server_default='RESTOCK',nullable=False),
        Column('triggering_observation_id',Uuid(),nullable=False),Column('previous_observation_id',Uuid(),nullable=False),
        Column('triggering_sequence',BigInteger(),nullable=False),Column('previous_sequence',BigInteger(),nullable=False),
        Column('simulated',Boolean(),server_default='true',nullable=False),
        Column('created_at',DateTime(timezone=True),server_default=func.now(),nullable=False),
        ForeignKeyConstraint(['product_id','simulated'],['stocktracker.products.id','stocktracker.products.simulated'],ondelete='RESTRICT',name='fk_stock_events_product_simulated'),
        ForeignKeyConstraint(['triggering_observation_id','product_id','simulated','triggering_sequence'],['stocktracker.stock_check_attempts.id','stocktracker.stock_check_attempts.product_id','stocktracker.stock_check_attempts.simulated','stocktracker.stock_check_attempts.mock_sequence'],ondelete='RESTRICT',name='fk_stock_events_trigger'),
        ForeignKeyConstraint(['previous_observation_id','product_id','simulated','previous_sequence'],['stocktracker.stock_check_attempts.id','stocktracker.stock_check_attempts.product_id','stocktracker.stock_check_attempts.simulated','stocktracker.stock_check_attempts.mock_sequence'],ondelete='RESTRICT',name='fk_stock_events_previous'),
        UniqueConstraint('triggering_observation_id',name='uq_stock_events_trigger'),
        CheckConstraint('simulated',name='simulated'),
        CheckConstraint('previous_sequence > 0 AND triggering_sequence = previous_sequence + 1',name='adjacent'),
        Index('ix_stock_events_product_sequence','product_id',text('triggering_sequence DESC'),text('id DESC')),schema='stocktracker')


def outbox_before_notifications(metadata):
    return Table('notification_outbox',metadata,
        Column('id',Uuid(),primary_key=True,nullable=False),
        Column('created_at',DateTime(timezone=True),server_default=func.now(),nullable=False),
        Column('subscription_id',Uuid(),ForeignKey('stocktracker.user_subscriptions.id',ondelete='RESTRICT'),nullable=False),
        Column('event_key',String(128),nullable=False),
        Column('notification_type',Enum('AVAILABILITY_CHANGED',name='notification_type',native_enum=False,create_constraint=True),server_default='AVAILABILITY_CHANGED',nullable=False),
        Column('channel',Enum('EMAIL','TELEGRAM',name='delivery_channel',native_enum=False,create_constraint=True),server_default='EMAIL',nullable=False),
        Column('state',Enum('PENDING','RETRY','DELIVERED','FAILED',name='delivery_state',native_enum=False,create_constraint=True),server_default='PENDING',nullable=False),
        Column('available_at',DateTime(timezone=True),server_default=func.now(),nullable=False),
        Column('last_attempted_at',DateTime(timezone=True),nullable=True),Column('delivered_at',DateTime(timezone=True),nullable=True),
        Column('attempt_count',Integer(),server_default='0',nullable=False),
        UniqueConstraint('event_key',name='uq_notification_outbox_event_key'),
        CheckConstraint('length(btrim(event_key)) > 0',name='event_key'),
        CheckConstraint('attempt_count >= 0',name='attempt_count'),
        CheckConstraint('(attempt_count = 0 AND last_attempted_at IS NULL) OR (attempt_count > 0 AND last_attempted_at IS NOT NULL)',name='attempt_history'),
        CheckConstraint("(state = 'DELIVERED' AND delivered_at IS NOT NULL AND attempt_count > 0) OR (state <> 'DELIVERED' AND delivered_at IS NULL)",name='acknowledgement'),
        CheckConstraint('last_attempted_at IS NULL OR last_attempted_at >= created_at',name='attempt_order'),
        CheckConstraint('delivered_at IS NULL OR delivered_at >= last_attempted_at',name='delivery_order'),
        Index('ix_notification_outbox_due','state','available_at','id'),
        Index('ix_notification_outbox_subscription','subscription_id'),schema='stocktracker')


def users_before_email(metadata):
    table=users_before_scheduler(metadata)
    table.append_column(Column('scheduler_turn',BigInteger(),server_default='0',nullable=False))
    table.append_constraint(CheckConstraint('scheduler_turn >= 0',name='scheduler_turn'))
    Index('ix_users_scheduler_turn',table.c.scheduler_turn,table.c.id)
    return table


def outbox_before_email(metadata):
    return Table('notification_outbox',metadata,
        Column('id',Uuid(),primary_key=True,nullable=False),Column('created_at',DateTime(timezone=True),server_default=func.now(),nullable=False),
        Column('subscription_id',Uuid(),ForeignKey('stocktracker.user_subscriptions.id',ondelete='RESTRICT'),nullable=True),
        Column('event_id',Uuid(),nullable=True),Column('recipient_id',Uuid(),ForeignKey('stocktracker.users.id',ondelete='RESTRICT'),nullable=True),
        Column('product_id',Uuid(),nullable=True),Column('source_subscription_id',Uuid(),nullable=True),
        Column('event_key',String(128),nullable=False),
        Column('notification_type',Enum('AVAILABILITY_CHANGED','RESTOCK',name='notification_type',native_enum=False,create_constraint=True),server_default='AVAILABILITY_CHANGED',nullable=False),
        Column('channel',Enum('EMAIL','TELEGRAM','INTERNAL',name='delivery_channel',native_enum=False,create_constraint=True),server_default='EMAIL',nullable=False),
        Column('state',Enum('PENDING','RETRY','DELIVERED','FAILED','CANCELED',name='delivery_state',native_enum=False,create_constraint=True),server_default='PENDING',nullable=False),
        Column('available_at',DateTime(timezone=True),server_default=func.now(),nullable=False),Column('last_attempted_at',DateTime(timezone=True),nullable=True),
        Column('delivered_at',DateTime(timezone=True),nullable=True),Column('attempt_count',Integer(),server_default='0',nullable=False),
        UniqueConstraint('event_key',name='uq_notification_outbox_event_key'),
        UniqueConstraint('event_id','recipient_id','channel',name='uq_notification_outbox_event_recipient_channel'),
        ForeignKeyConstraint(['event_id','product_id'],['stocktracker.stock_events.id','stocktracker.stock_events.product_id'],ondelete='RESTRICT',name='fk_notification_outbox_event_product'),
        ForeignKeyConstraint(['subscription_id','recipient_id','product_id'],['stocktracker.user_subscriptions.id','stocktracker.user_subscriptions.user_id','stocktracker.user_subscriptions.product_id'],ondelete='RESTRICT',name='fk_notification_outbox_recipient_subscription'),
        CheckConstraint("(channel = 'INTERNAL' AND notification_type = 'RESTOCK' AND event_id IS NOT NULL AND recipient_id IS NOT NULL AND product_id IS NOT NULL AND source_subscription_id IS NOT NULL AND state IN ('PENDING','CANCELED') AND attempt_count = 0 AND last_attempted_at IS NULL AND delivered_at IS NULL) OR (channel IN ('EMAIL','TELEGRAM') AND notification_type = 'AVAILABILITY_CHANGED' AND event_id IS NULL AND recipient_id IS NULL AND product_id IS NULL AND source_subscription_id IS NULL AND subscription_id IS NOT NULL)",name='purpose'),
        CheckConstraint('subscription_id IS NULL OR source_subscription_id IS NULL OR subscription_id = source_subscription_id',name='source_subscription'),
        CheckConstraint("channel <> 'INTERNAL' OR subscription_id IS NOT NULL OR state = 'CANCELED'",name='detached_canceled'),
        CheckConstraint('length(btrim(event_key)) > 0',name='event_key'),
        CheckConstraint('attempt_count >= 0',name='attempt_count'),
        CheckConstraint('(attempt_count = 0 AND last_attempted_at IS NULL) OR (attempt_count > 0 AND last_attempted_at IS NOT NULL)',name='attempt_history'),
        CheckConstraint("(state = 'DELIVERED' AND delivered_at IS NOT NULL AND attempt_count > 0) OR (state <> 'DELIVERED' AND delivered_at IS NULL)",name='acknowledgement'),
        CheckConstraint('last_attempted_at IS NULL OR last_attempted_at >= created_at',name='attempt_order'),
        CheckConstraint('delivered_at IS NULL OR delivered_at >= last_attempted_at',name='delivery_order'),
        Index('ix_notification_outbox_due','state','available_at','id'),Index('ix_notification_outbox_subscription','subscription_id'),
        Index('ix_notification_outbox_recipient','recipient_id','created_at','id'),schema='stocktracker')


def outbox_before_telegram(metadata):
    table=outbox_before_email(metadata)
    table.c.state.type=Enum('PENDING','RETRY','DELIVERED','FAILED','CANCELED','TEST_ACCEPTED',name='delivery_state',native_enum=False,create_constraint=True)
    for name,type_ in [('email_authorization_id',Uuid()),('email_identity_digest',String(64)),('email_verified_at',DateTime(timezone=True)),('email_consented_at',DateTime(timezone=True))]:
        table.append_column(Column(name,type_,nullable=True))
    for c in list(table.constraints):
        if str(c.name) in {'ck_notification_outbox_purpose','ck_notification_outbox_detached_canceled','ck_notification_outbox_delivery_state'}:table.constraints.remove(c)
    table.append_constraint(CheckConstraint("(channel = 'INTERNAL' AND notification_type = 'RESTOCK' AND event_id IS NOT NULL AND recipient_id IS NOT NULL AND product_id IS NOT NULL AND source_subscription_id IS NOT NULL AND state IN ('PENDING','CANCELED') AND attempt_count = 0 AND last_attempted_at IS NULL AND delivered_at IS NULL AND email_authorization_id IS NULL AND email_identity_digest IS NULL AND email_verified_at IS NULL AND email_consented_at IS NULL) OR (channel = 'EMAIL' AND notification_type = 'RESTOCK' AND event_id IS NOT NULL AND recipient_id IS NOT NULL AND product_id IS NOT NULL AND source_subscription_id IS NOT NULL AND email_authorization_id IS NOT NULL AND email_identity_digest IS NOT NULL AND email_identity_digest ~ '^[0-9a-f]{64}$' AND email_verified_at IS NOT NULL AND email_consented_at IS NOT NULL AND email_verified_at <= email_consented_at AND email_consented_at <= created_at AND state IN ('PENDING','RETRY','FAILED','CANCELED','TEST_ACCEPTED') AND attempt_count BETWEEN 0 AND 3 AND delivered_at IS NULL AND ((state = 'PENDING' AND attempt_count = 0) OR state = 'CANCELED' OR (state IN ('RETRY','FAILED','TEST_ACCEPTED') AND attempt_count > 0))) OR (channel IN ('EMAIL','TELEGRAM') AND notification_type = 'AVAILABILITY_CHANGED' AND event_id IS NULL AND recipient_id IS NULL AND product_id IS NULL AND source_subscription_id IS NULL AND subscription_id IS NOT NULL AND state <> 'TEST_ACCEPTED' AND email_authorization_id IS NULL AND email_identity_digest IS NULL AND email_verified_at IS NULL AND email_consented_at IS NULL)",name='purpose'))
    table.append_constraint(CheckConstraint("notification_type <> 'RESTOCK' OR subscription_id IS NOT NULL OR state = 'CANCELED' OR (channel = 'EMAIL' AND state IN ('TEST_ACCEPTED','FAILED'))",name='detached_canceled'))
    table.append_constraint(CheckConstraint("state IN ('PENDING','RETRY','DELIVERED','FAILED','CANCELED','TEST_ACCEPTED')",name="delivery_state"))
    table.append_constraint(UniqueConstraint("id","channel","notification_type",name="uq_notification_outbox_attempt_reference"))
    return table


def outbox_before_reliability(metadata):
    """Frozen revision 0009 outbox, before leases; never imports current models."""
    table=outbox_before_telegram(metadata)
    for name,type_ in [('telegram_binding_id',Uuid()),('telegram_authorization_id',Uuid()),('telegram_provenance',String(9))]:
        table.append_column(Column(name,type_,nullable=True))
    for c in list(table.constraints):
        if str(c.name) in {'ck_notification_outbox_purpose','ck_notification_outbox_detached_canceled'}:table.constraints.remove(c)
    table.append_constraint(CheckConstraint("((channel = 'INTERNAL' AND notification_type = 'RESTOCK' AND event_id IS NOT NULL AND recipient_id IS NOT NULL AND product_id IS NOT NULL AND source_subscription_id IS NOT NULL AND state IN ('PENDING','CANCELED') AND attempt_count = 0 AND last_attempted_at IS NULL AND delivered_at IS NULL AND email_authorization_id IS NULL AND email_identity_digest IS NULL AND email_verified_at IS NULL AND email_consented_at IS NULL) OR (channel = 'EMAIL' AND notification_type = 'RESTOCK' AND event_id IS NOT NULL AND recipient_id IS NOT NULL AND product_id IS NOT NULL AND source_subscription_id IS NOT NULL AND email_authorization_id IS NOT NULL AND email_identity_digest IS NOT NULL AND email_identity_digest ~ '^[0-9a-f]{64}$' AND email_verified_at IS NOT NULL AND email_consented_at IS NOT NULL AND email_verified_at <= email_consented_at AND email_consented_at <= created_at AND state IN ('PENDING','RETRY','FAILED','CANCELED','TEST_ACCEPTED') AND attempt_count BETWEEN 0 AND 3 AND delivered_at IS NULL AND ((state = 'PENDING' AND attempt_count = 0) OR state = 'CANCELED' OR (state IN ('RETRY','FAILED','TEST_ACCEPTED') AND attempt_count > 0))) OR (channel IN ('EMAIL','TELEGRAM') AND notification_type = 'AVAILABILITY_CHANGED' AND event_id IS NULL AND recipient_id IS NULL AND product_id IS NULL AND source_subscription_id IS NULL AND subscription_id IS NOT NULL AND state <> 'TEST_ACCEPTED' AND email_authorization_id IS NULL AND email_identity_digest IS NULL AND email_verified_at IS NULL AND email_consented_at IS NULL)) AND (telegram_binding_id IS NULL AND telegram_authorization_id IS NULL AND telegram_provenance IS NULL) OR (channel = 'TELEGRAM' AND notification_type = 'RESTOCK' AND event_id IS NOT NULL AND recipient_id IS NOT NULL AND product_id IS NOT NULL AND source_subscription_id IS NOT NULL AND telegram_binding_id IS NOT NULL AND telegram_authorization_id IS NOT NULL AND telegram_provenance IS NOT NULL AND telegram_provenance = 'TEST_ONLY' AND email_authorization_id IS NULL AND email_identity_digest IS NULL AND email_verified_at IS NULL AND email_consented_at IS NULL AND state IN ('PENDING','CANCELED','TEST_ACCEPTED','FAILED') AND delivered_at IS NULL AND ((state = 'PENDING' AND attempt_count = 0) OR (state IN ('TEST_ACCEPTED','FAILED') AND attempt_count = 1) OR (state = 'CANCELED' AND attempt_count = 0)))",name='purpose'))
    table.append_constraint(CheckConstraint("notification_type <> 'RESTOCK' OR subscription_id IS NOT NULL OR state = 'CANCELED' OR (channel IN ('EMAIL','TELEGRAM') AND state IN ('TEST_ACCEPTED','FAILED'))",name='detached_canceled'))
    table.append_constraint(ForeignKeyConstraint(['telegram_binding_id','recipient_id'],['stocktracker.telegram_bindings.id','stocktracker.telegram_bindings.user_id'],ondelete='RESTRICT',name='fk_notification_outbox_telegram_owner'))
    return table
