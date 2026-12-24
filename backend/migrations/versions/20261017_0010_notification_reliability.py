"""Frozen local notification leases and attempt evidence. Revision 0010, revises 0009."""
from alembic import op
import sqlalchemy as sa
revision='20261017_0010'
down_revision='20261017_0009'
branch_labels=None
depends_on=None


def upgrade():
    op.add_column('notification_outbox',sa.Column('claim_digest',sa.String(64),nullable=True),schema='stocktracker')
    op.add_column('notification_outbox',sa.Column('lease_generation',sa.BigInteger(),nullable=False,server_default='0'),schema='stocktracker')
    op.add_column('notification_outbox',sa.Column('claimed_at',sa.DateTime(timezone=True),nullable=True),schema='stocktracker')
    op.add_column('notification_outbox',sa.Column('lease_expires_at',sa.DateTime(timezone=True),nullable=True),schema='stocktracker')
    op.add_column('notification_outbox',sa.Column('dispatch_started_at',sa.DateTime(timezone=True),nullable=True),schema='stocktracker')
    op.add_column('notification_outbox',sa.Column('active_attempt_id',sa.Uuid(),nullable=True),schema='stocktracker')
    op.add_column('notification_outbox',sa.Column('terminal_reason',sa.String(32),nullable=True),schema='stocktracker')
    op.drop_constraint(op.f('ck_notification_outbox_purpose'),'notification_outbox',type_='check',schema='stocktracker')
    op.create_check_constraint(op.f('ck_notification_outbox_purpose'),'notification_outbox',"((channel = 'INTERNAL' AND notification_type = 'RESTOCK' AND event_id IS NOT NULL AND recipient_id IS NOT NULL AND product_id IS NOT NULL AND source_subscription_id IS NOT NULL AND state IN ('PENDING','CANCELED') AND attempt_count = 0 AND last_attempted_at IS NULL AND delivered_at IS NULL AND email_authorization_id IS NULL AND email_identity_digest IS NULL AND email_verified_at IS NULL AND email_consented_at IS NULL) OR (channel = 'EMAIL' AND notification_type = 'RESTOCK' AND event_id IS NOT NULL AND recipient_id IS NOT NULL AND product_id IS NOT NULL AND source_subscription_id IS NOT NULL AND email_authorization_id IS NOT NULL AND email_identity_digest IS NOT NULL AND email_identity_digest ~ '^[0-9a-f]{64}$' AND email_verified_at IS NOT NULL AND email_consented_at IS NOT NULL AND email_verified_at <= email_consented_at AND email_consented_at <= created_at AND state IN ('PENDING','RETRY','FAILED','CANCELED','TEST_ACCEPTED') AND attempt_count BETWEEN 0 AND 3 AND delivered_at IS NULL AND ((state = 'PENDING' AND (attempt_count = 0 OR dispatch_started_at IS NOT NULL)) OR state = 'CANCELED' OR (state IN ('RETRY','FAILED','TEST_ACCEPTED') AND attempt_count > 0))) OR (channel IN ('EMAIL','TELEGRAM') AND notification_type = 'AVAILABILITY_CHANGED' AND event_id IS NULL AND recipient_id IS NULL AND product_id IS NULL AND source_subscription_id IS NULL AND subscription_id IS NOT NULL AND state <> 'TEST_ACCEPTED' AND email_authorization_id IS NULL AND email_identity_digest IS NULL AND email_verified_at IS NULL AND email_consented_at IS NULL)) AND (telegram_binding_id IS NULL AND telegram_authorization_id IS NULL AND telegram_provenance IS NULL) OR (channel = 'TELEGRAM' AND notification_type = 'RESTOCK' AND event_id IS NOT NULL AND recipient_id IS NOT NULL AND product_id IS NOT NULL AND source_subscription_id IS NOT NULL AND telegram_binding_id IS NOT NULL AND telegram_authorization_id IS NOT NULL AND telegram_provenance IS NOT NULL AND telegram_provenance = 'TEST_ONLY' AND email_authorization_id IS NULL AND email_identity_digest IS NULL AND email_verified_at IS NULL AND email_consented_at IS NULL AND state IN ('PENDING','CANCELED','TEST_ACCEPTED','FAILED') AND delivered_at IS NULL AND ((state = 'PENDING' AND (attempt_count = 0 OR dispatch_started_at IS NOT NULL)) OR (state IN ('TEST_ACCEPTED','FAILED') AND attempt_count = 1) OR (state = 'CANCELED' AND attempt_count BETWEEN 0 AND 1)))",schema='stocktracker')
    op.create_check_constraint(op.f('ck_notification_outbox_lease_generation'),'notification_outbox','lease_generation >= 0',schema='stocktracker')
    op.create_check_constraint(op.f('ck_notification_outbox_lease_shape'),'notification_outbox',"(claim_digest IS NULL AND claimed_at IS NULL AND lease_expires_at IS NULL AND dispatch_started_at IS NULL AND active_attempt_id IS NULL) OR (claim_digest IS NOT NULL AND claimed_at IS NOT NULL AND lease_expires_at IS NOT NULL AND claim_digest ~ '^[0-9a-f]{64}$' AND lease_generation > 0 AND lease_expires_at >= claimed_at + interval '5 seconds' AND lease_expires_at <= claimed_at + interval '300 seconds' AND notification_type = 'RESTOCK' AND channel IN ('EMAIL','TELEGRAM') AND state IN ('PENDING','RETRY') AND terminal_reason IS NULL AND ((dispatch_started_at IS NULL AND active_attempt_id IS NULL) OR (dispatch_started_at IS NOT NULL AND active_attempt_id IS NOT NULL AND dispatch_started_at >= claimed_at AND dispatch_started_at < lease_expires_at AND last_attempted_at IS NOT NULL AND last_attempted_at = dispatch_started_at AND attempt_count > 0)))",schema='stocktracker')
    op.create_check_constraint(op.f('ck_notification_outbox_terminal_reason'),'notification_outbox',"terminal_reason IS NULL OR (notification_type = 'RESTOCK' AND channel IN ('EMAIL','TELEGRAM') AND ((state = 'TEST_ACCEPTED' AND terminal_reason = 'LOCAL_TEST_ACCEPTED') OR (state = 'CANCELED' AND terminal_reason = 'AUTHORIZATION_REVOKED') OR (state = 'FAILED' AND terminal_reason IN ('PERMANENT_FAILURE','ATTEMPTS_EXHAUSTED','AMBIGUOUS'))))",schema='stocktracker')
    op.create_check_constraint(op.f('ck_notification_outbox_delivery_attempt_limit'),'notification_outbox',"notification_type <> 'RESTOCK' OR channel NOT IN ('EMAIL','TELEGRAM') OR (channel = 'EMAIL' AND attempt_count BETWEEN 0 AND 3) OR (channel = 'TELEGRAM' AND attempt_count BETWEEN 0 AND 1)",schema='stocktracker')
    op.create_unique_constraint('uq_notification_outbox_claim_digest','notification_outbox',['claim_digest'],schema='stocktracker')
    op.create_index('ix_notification_outbox_lease_expiry','notification_outbox',['lease_expires_at','id'],schema='stocktracker',postgresql_where=sa.text('claim_digest IS NOT NULL'))
    op.create_table('notification_delivery_attempts',
        sa.Column('outbox_id',sa.Uuid(),nullable=False),
        sa.Column('channel',sa.String(8),nullable=False),
        sa.Column('notification_type',sa.String(20),nullable=False,server_default='RESTOCK'),
        sa.Column('attempt_number',sa.Integer(),nullable=False),
        sa.Column('generation',sa.BigInteger(),nullable=False),
        sa.Column('claim_digest',sa.String(64),nullable=False),
        sa.Column('attempted_at',sa.DateTime(timezone=True),nullable=False),
        sa.Column('completed_at',sa.DateTime(timezone=True),nullable=False),
        sa.Column('outcome',sa.String(32),nullable=False),
        sa.Column('simulated',sa.Boolean(),nullable=False,server_default=sa.true()),
        sa.Column('id',sa.Uuid(),nullable=False),
        sa.CheckConstraint("generation > 0 AND claim_digest ~ '^[0-9a-f]{64}$'",name=op.f('ck_notification_delivery_attempts_claim')),
        sa.CheckConstraint("attempt_number BETWEEN 1 AND 3 AND (channel = 'EMAIL' OR attempt_number = 1)",name=op.f('ck_notification_delivery_attempts_number')),
        sa.CheckConstraint("outcome IN ('TEST_ACCEPTED','TEST_RETRYABLE_FAILURE','TEST_PERMANENT_FAILURE','TEST_AMBIGUOUS','TEST_AUTHORIZATION_REVOKED')",name=op.f('ck_notification_delivery_attempts_outcome')),
        sa.CheckConstraint("channel IN ('EMAIL','TELEGRAM') AND notification_type = 'RESTOCK'",name=op.f('ck_notification_delivery_attempts_purpose')),
        sa.CheckConstraint('simulated',name=op.f('ck_notification_delivery_attempts_simulated')),
        sa.CheckConstraint('completed_at >= attempted_at',name=op.f('ck_notification_delivery_attempts_time_order')),
        sa.ForeignKeyConstraint(['outbox_id', 'channel', 'notification_type'],['stocktracker.notification_outbox.id', 'stocktracker.notification_outbox.channel', 'stocktracker.notification_outbox.notification_type'],ondelete='RESTRICT',name=op.f('fk_notification_delivery_attempts_work')),
        sa.PrimaryKeyConstraint('id',name=op.f('pk_notification_delivery_attempts')),
        sa.UniqueConstraint('claim_digest',name=op.f('uq_notification_delivery_attempts_claim')),
        sa.UniqueConstraint('outbox_id','generation',name=op.f('uq_notification_delivery_attempts_generation')),
        sa.UniqueConstraint('outbox_id','attempt_number',name=op.f('uq_notification_delivery_attempts_number')),
        schema='stocktracker')
    op.execute('REVOKE UPDATE ON stocktracker.notification_delivery_attempts FROM stocktracker_app')


def downgrade():
    raise RuntimeError('Delivery attempt history requires retention review; no automatic destructive downgrade.')
