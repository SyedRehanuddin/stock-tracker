"""Initial six-table StockTracker schema, frozen from Day 4 declarations.

Revision ID: 20261017_0001
Revises: none
"""
from alembic import op, context
import sqlalchemy as sa

revision = '20261017_0001'
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    # Frozen explicit DDL, reviewed against Day 4 model declarations.
    op.create_table('products',
    sa.Column('namespace', sa.String(length=64), nullable=False),
    sa.Column('external_id', sa.String(length=256), nullable=False),
    sa.Column('seller_id', sa.String(length=256), nullable=True),
    sa.Column('delivery_region', sa.String(length=256), nullable=True),
    sa.Column('condition', sa.String(length=64), nullable=True),
    sa.Column('display_name', sa.String(length=512), nullable=False),
    sa.Column('simulated', sa.Boolean(), nullable=False),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("namespace <> 'mock' OR simulated", name=op.f('ck_products_mock_is_simulated')),
    sa.CheckConstraint('condition IS NULL OR (condition = btrim(condition) AND length(condition) > 0)', name=op.f('ck_products_condition')),
    sa.CheckConstraint('delivery_region IS NULL OR (delivery_region = btrim(delivery_region) AND length(delivery_region) > 0)', name=op.f('ck_products_delivery_region')),
    sa.CheckConstraint('external_id = btrim(external_id) AND length(external_id) > 0', name=op.f('ck_products_external_id')),
    sa.CheckConstraint('length(btrim(display_name)) > 0', name=op.f('ck_products_display_name')),
    sa.CheckConstraint('namespace = lower(btrim(namespace)) AND length(namespace) > 0', name=op.f('ck_products_namespace')),
    sa.CheckConstraint('seller_id IS NULL OR (seller_id = btrim(seller_id) AND length(seller_id) > 0)', name=op.f('ck_products_seller_id')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_products')),
    sa.UniqueConstraint('id', 'simulated', name='uq_products_id_simulated'),
    sa.UniqueConstraint('namespace', 'external_id', 'seller_id', 'delivery_region', 'condition', name='uq_products_identity_context', postgresql_nulls_not_distinct=True),
    schema='stocktracker'
    )
    op.create_table('users',
    sa.Column('email', sa.String(length=320), nullable=False),
    sa.Column('status', sa.Enum('ACTIVE', 'DISABLED', name=op.f('ck_users_account_status'), native_enum=False, create_constraint=True), server_default='ACTIVE', nullable=False),
    sa.Column('role', sa.Enum('MEMBER', 'ADMIN', name=op.f('ck_users_account_role'), native_enum=False, create_constraint=True), server_default='MEMBER', nullable=False),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('email = lower(btrim(email)) AND length(email) > 0', name=op.f('ck_users_normalized_email')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_users')),
    sa.UniqueConstraint('email', name='uq_users_email'),
    schema='stocktracker'
    )
    op.create_table('stock_check_attempts',
    sa.Column('product_id', sa.Uuid(), nullable=False),
    sa.Column('simulated', sa.Boolean(), nullable=False),
    sa.Column('provider_id', sa.String(length=64), nullable=False),
    sa.Column('availability', sa.Enum('AVAILABLE', 'UNAVAILABLE', 'UNKNOWN', name=op.f('ck_stock_check_attempts_availability'), native_enum=False, create_constraint=True), nullable=False),
    sa.Column('check_started_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('check_completed_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('observed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('error_code', sa.Enum('INVALID_IDENTIFIER', 'UNSUPPORTED_IDENTIFIER', 'PRODUCT_NOT_FOUND', 'TIMEOUT', 'TEMPORARY_FAILURE', 'INVALID_DATA', 'IDENTITY_MISMATCH', 'UNKNOWN_AVAILABILITY', 'STALE_OBSERVATION', name=op.f('ck_stock_check_attempts_provider_error_code'), native_enum=False, create_constraint=True), nullable=True),
    sa.Column('error_details', sa.String(length=512), nullable=True),
    sa.Column('retryable', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.CheckConstraint("(availability = 'UNKNOWN' AND error_code IS NOT NULL) OR (availability IN ('AVAILABLE','UNAVAILABLE') AND error_code IS NULL AND error_details IS NULL AND observed_at IS NOT NULL AND NOT retryable)", name=op.f('ck_stock_check_attempts_outcome')),
    sa.CheckConstraint("provider_id <> 'mock-stock' OR simulated", name=op.f('ck_stock_check_attempts_mock_is_simulated')),
    sa.CheckConstraint('check_completed_at >= check_started_at', name=op.f('ck_stock_check_attempts_check_order')),
    sa.CheckConstraint('length(btrim(provider_id)) > 0', name=op.f('ck_stock_check_attempts_provider')),
    sa.CheckConstraint('observed_at IS NULL OR observed_at <= check_completed_at', name=op.f('ck_stock_check_attempts_observation_order')),
    sa.ForeignKeyConstraint(['product_id', 'simulated'], ['stocktracker.products.id', 'stocktracker.products.simulated'], name='fk_stock_check_attempts_product_simulated', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_stock_check_attempts')),
    schema='stocktracker'
    )
    op.create_index('ix_stock_check_attempts_product_time', 'stock_check_attempts', ['product_id', 'check_started_at', 'id'], unique=False, schema='stocktracker')
    op.create_table('user_settings',
    sa.Column('user_id', sa.Uuid(), nullable=False),
    sa.Column('notifications_enabled', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.Column('email_enabled', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.Column('telegram_enabled', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('notification_mode', sa.Enum('CHANGE_ONLY', 'EVERY_CHECK', name=op.f('ck_user_settings_notification_mode'), native_enum=False, create_constraint=True), server_default='CHANGE_ONLY', nullable=False),
    sa.Column('default_check_interval_seconds', sa.Integer(), server_default='900', nullable=False),
    sa.Column('paused', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('default_check_interval_seconds > 0', name=op.f('ck_user_settings_interval')),
    sa.ForeignKeyConstraint(['user_id'], ['stocktracker.users.id'], name=op.f('fk_user_settings_user_id_users'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('user_id', name=op.f('pk_user_settings')),
    schema='stocktracker'
    )
    op.create_table('user_subscriptions',
    sa.Column('user_id', sa.Uuid(), nullable=False),
    sa.Column('product_id', sa.Uuid(), nullable=False),
    sa.Column('status', sa.Enum('ACTIVE', 'PAUSED', name=op.f('ck_user_subscriptions_subscription_status'), native_enum=False, create_constraint=True), server_default='ACTIVE', nullable=False),
    sa.Column('check_interval_seconds', sa.Integer(), server_default='900', nullable=False),
    sa.Column('next_check_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('check_interval_seconds > 0', name=op.f('ck_user_subscriptions_interval')),
    sa.ForeignKeyConstraint(['product_id'], ['stocktracker.products.id'], name=op.f('fk_user_subscriptions_product_id_products'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['user_id'], ['stocktracker.users.id'], name=op.f('fk_user_subscriptions_user_id_users'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_user_subscriptions')),
    sa.UniqueConstraint('user_id', 'product_id', name='uq_user_subscriptions_user_product'),
    schema='stocktracker'
    )
    op.create_index('ix_user_subscriptions_due', 'user_subscriptions', ['status', 'next_check_at', 'id'], unique=False, schema='stocktracker')
    op.create_index('ix_user_subscriptions_product', 'user_subscriptions', ['product_id'], unique=False, schema='stocktracker')
    op.create_table('notification_outbox',
    sa.Column('subscription_id', sa.Uuid(), nullable=False),
    sa.Column('event_key', sa.String(length=128), nullable=False),
    sa.Column('notification_type', sa.Enum('AVAILABILITY_CHANGED', name=op.f('ck_notification_outbox_notification_type'), native_enum=False, create_constraint=True), server_default='AVAILABILITY_CHANGED', nullable=False),
    sa.Column('channel', sa.Enum('EMAIL', 'TELEGRAM', name=op.f('ck_notification_outbox_delivery_channel'), native_enum=False, create_constraint=True), server_default='EMAIL', nullable=False),
    sa.Column('state', sa.Enum('PENDING', 'RETRY', 'DELIVERED', 'FAILED', name=op.f('ck_notification_outbox_delivery_state'), native_enum=False, create_constraint=True), server_default='PENDING', nullable=False),
    sa.Column('available_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('last_attempted_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('delivered_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('attempt_count', sa.Integer(), server_default='0', nullable=False),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("(state = 'DELIVERED' AND delivered_at IS NOT NULL AND attempt_count > 0) OR (state <> 'DELIVERED' AND delivered_at IS NULL)", name=op.f('ck_notification_outbox_acknowledgement')),
    sa.CheckConstraint('(attempt_count = 0 AND last_attempted_at IS NULL) OR (attempt_count > 0 AND last_attempted_at IS NOT NULL)', name=op.f('ck_notification_outbox_attempt_history')),
    sa.CheckConstraint('attempt_count >= 0', name=op.f('ck_notification_outbox_attempt_count')),
    sa.CheckConstraint('delivered_at IS NULL OR delivered_at >= last_attempted_at', name=op.f('ck_notification_outbox_delivery_order')),
    sa.CheckConstraint('last_attempted_at IS NULL OR last_attempted_at >= created_at', name=op.f('ck_notification_outbox_attempt_order')),
    sa.CheckConstraint('length(btrim(event_key)) > 0', name=op.f('ck_notification_outbox_event_key')),
    sa.ForeignKeyConstraint(['subscription_id'], ['stocktracker.user_subscriptions.id'], name=op.f('fk_notification_outbox_subscription_id_user_subscriptions'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_notification_outbox')),
    sa.UniqueConstraint('event_key', name='uq_notification_outbox_event_key'),
    schema='stocktracker'
    )
    op.create_index('ix_notification_outbox_due', 'notification_outbox', ['state', 'available_at', 'id'], unique=False, schema='stocktracker')
    op.create_index('ix_notification_outbox_subscription', 'notification_outbox', ['subscription_id'], unique=False, schema='stocktracker')


    # Application DML is limited to business tables; migration history is read-only.
    for table in ('users','products','user_subscriptions','stock_check_attempts','notification_outbox','user_settings'):
        op.execute(sa.text(f'GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE stocktracker.{table} TO stocktracker_app'))
    op.execute(sa.text('REVOKE ALL ON TABLE stocktracker.alembic_version FROM stocktracker_app'))
    op.execute(sa.text('GRANT SELECT ON TABLE stocktracker.alembic_version TO stocktracker_app'))


def downgrade():
    # A deliberate downgrade may destroy data; never permit it on development.
    if context.is_offline_mode() or op.get_bind().scalar(sa.text('SELECT current_database()')) != 'stocktracker_v2_test':
        raise RuntimeError('Downgrade is restricted to the dedicated test database.')
    for table in ('notification_outbox','stock_check_attempts','user_settings','user_subscriptions','products','users'):
        op.drop_table(table,schema='stocktracker')
