"""Offline context preferences and terminal eligibility evidence; no delivery.

Frozen additive DDL; no seeds, backfill, activation or destructive downgrade.
"""
from alembic import op
import sqlalchemy as sa

revision = '20261021_0015'
down_revision = '20261021_0014'
branch_labels = None
depends_on = None


def upgrade():
    op.create_unique_constraint('uq_observation_streams_alert_reference', 'observation_streams', ['id','product_id'], schema='stocktracker')
    op.create_unique_constraint('uq_stock_check_attempts_alert_reference', 'stock_check_attempts', ['id','stream_id','stream_sequence'], schema='stocktracker')
    op.add_column('real_check_beneficiaries', sa.Column('alert_preference_revision', sa.Uuid(), nullable=True), schema='stocktracker')
    op.create_table('tracking_alert_preferences',
        sa.Column('subscription_id', sa.Uuid(), nullable=False),
        sa.Column('stream_id', sa.Uuid(), nullable=False),
        sa.Column('recipient_id', sa.Uuid(), nullable=False),
        sa.Column('product_id', sa.Uuid(), nullable=False),
        sa.Column('revision', sa.Uuid(), nullable=False),
        sa.Column('baseline_sequence', sa.BigInteger(), nullable=False, server_default=sa.text('0')),
        sa.Column('target_price_inr', sa.Numeric(), nullable=True),
        sa.Column('restock_enabled', sa.Boolean(), nullable=False, server_default=sa.text('false')),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
        sa.CheckConstraint('baseline_sequence >= 0', name=op.f('ck_tracking_alert_preferences_baseline')),
        sa.CheckConstraint("target_price_inr IS NULL OR (target_price_inr >= 0 AND target_price_inr::text NOT IN ('NaN','Infinity','-Infinity'))", name=op.f('ck_tracking_alert_preferences_target')),
        sa.CheckConstraint('isfinite(created_at) AND isfinite(updated_at) AND updated_at >= created_at', name=op.f('ck_tracking_alert_preferences_time')),
        sa.ForeignKeyConstraint(['subscription_id', 'recipient_id', 'product_id'], ['stocktracker.user_subscriptions.id', 'stocktracker.user_subscriptions.user_id', 'stocktracker.user_subscriptions.product_id'], ondelete='CASCADE', name='fk_tracking_alert_preferences_owner'),
        sa.ForeignKeyConstraint(['stream_id', 'product_id'], ['stocktracker.observation_streams.id', 'stocktracker.observation_streams.product_id'], ondelete='RESTRICT', name='fk_tracking_alert_preferences_stream'),
        sa.PrimaryKeyConstraint('subscription_id', 'stream_id', name='pk_tracking_alert_preferences'),
        schema='stocktracker')
    op.create_table('tracking_alert_decisions',
        sa.Column('subscription_id', sa.Uuid(), nullable=True),
        sa.Column('source_subscription_id', sa.Uuid(), nullable=False),
        sa.Column('recipient_id', sa.Uuid(), nullable=False),
        sa.Column('product_id', sa.Uuid(), nullable=False),
        sa.Column('stream_id', sa.Uuid(), nullable=False),
        sa.Column('triggering_observation_id', sa.Uuid(), nullable=False),
        sa.Column('triggering_sequence', sa.BigInteger(), nullable=False),
        sa.Column('previous_observation_id', sa.Uuid(), nullable=True),
        sa.Column('previous_sequence', sa.BigInteger(), nullable=True),
        sa.Column('preference_revision', sa.Uuid(), nullable=False),
        sa.Column('baseline_sequence', sa.BigInteger(), nullable=False),
        sa.Column('target_price_inr', sa.Numeric(), nullable=True),
        sa.Column('restock_enabled', sa.Boolean(), nullable=False),
        sa.Column('kind', sa.String(16), nullable=False),
        sa.Column('origin', sa.String(20), nullable=False, server_default='OFFLINE_FIXTURE'),
        sa.Column('delivery_allowed', sa.Boolean(), nullable=False, server_default=sa.text('false')),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
        sa.CheckConstraint('baseline_sequence >= 0 AND triggering_sequence > baseline_sequence', name=op.f('ck_tracking_alert_decisions_baseline')),
        sa.CheckConstraint("kind IN ('NO_ALERT','ALREADY_MET','TARGET_PRICE','RESTOCK') AND (kind NOT IN ('TARGET_PRICE','RESTOCK') OR (previous_observation_id IS NOT NULL AND previous_sequence > baseline_sequence)) AND (kind NOT IN ('TARGET_PRICE','ALREADY_MET') OR target_price_inr IS NOT NULL) AND (kind <> 'RESTOCK' OR restock_enabled)", name=op.f('ck_tracking_alert_decisions_kind')),
        sa.CheckConstraint("origin = 'OFFLINE_FIXTURE' AND NOT delivery_allowed", name=op.f('ck_tracking_alert_decisions_offline_only')),
        sa.CheckConstraint('(previous_observation_id IS NULL AND previous_sequence IS NULL) OR (previous_observation_id IS NOT NULL AND previous_sequence IS NOT NULL AND previous_sequence > 0 AND triggering_sequence = previous_sequence + 1 AND previous_observation_id <> triggering_observation_id)', name=op.f('ck_tracking_alert_decisions_previous')),
        sa.CheckConstraint('subscription_id IS NULL OR subscription_id = source_subscription_id', name=op.f('ck_tracking_alert_decisions_subscription')),
        sa.CheckConstraint("target_price_inr IS NULL OR (target_price_inr >= 0 AND target_price_inr::text NOT IN ('NaN','Infinity','-Infinity'))", name=op.f('ck_tracking_alert_decisions_target')),
        sa.CheckConstraint('isfinite(created_at)', name=op.f('ck_tracking_alert_decisions_time')),
        sa.ForeignKeyConstraint(['triggering_observation_id', 'stream_id', 'triggering_sequence'], ['stocktracker.stock_check_attempts.id', 'stocktracker.stock_check_attempts.stream_id', 'stocktracker.stock_check_attempts.stream_sequence'], ondelete='RESTRICT', name='fk_tracking_alert_decisions_current'),
        sa.ForeignKeyConstraint(['subscription_id', 'recipient_id', 'product_id'], ['stocktracker.user_subscriptions.id', 'stocktracker.user_subscriptions.user_id', 'stocktracker.user_subscriptions.product_id'], ondelete='RESTRICT', name='fk_tracking_alert_decisions_owner'),
        sa.ForeignKeyConstraint(['previous_observation_id', 'stream_id', 'previous_sequence'], ['stocktracker.stock_check_attempts.id', 'stocktracker.stock_check_attempts.stream_id', 'stocktracker.stock_check_attempts.stream_sequence'], ondelete='RESTRICT', name='fk_tracking_alert_decisions_previous'),
        sa.ForeignKeyConstraint(['recipient_id'], ['stocktracker.users.id'], ondelete='RESTRICT', name='fk_tracking_alert_decisions_recipient_id_users'),
        sa.ForeignKeyConstraint(['stream_id', 'product_id'], ['stocktracker.observation_streams.id', 'stocktracker.observation_streams.product_id'], ondelete='RESTRICT', name='fk_tracking_alert_decisions_stream'),
        sa.PrimaryKeyConstraint('id', name='pk_tracking_alert_decisions'),
        sa.UniqueConstraint('source_subscription_id', 'stream_id', 'triggering_observation_id', name='uq_tracking_alert_decisions_identity'),
        schema='stocktracker')
    op.create_index('ix_tracking_alert_decisions_recipient', 'tracking_alert_decisions', ['recipient_id', 'created_at', 'id'], schema='stocktracker')
    op.execute('REVOKE UPDATE, DELETE ON stocktracker.tracking_alert_decisions FROM stocktracker_app')
    op.execute('GRANT UPDATE (subscription_id) ON stocktracker.tracking_alert_decisions TO stocktracker_app')


def downgrade():
    raise RuntimeError('Alert preference/decision evidence requires retention review; no automatic destructive downgrade.')
