"""Frozen local email-test foundation. No application imports or outbound transport.
Revision ID: 20261017_0008
Revises: 20261017_0007
"""
from alembic import op
import sqlalchemy as sa
revision='20261017_0008'
down_revision='20261017_0007'
branch_labels=None
depends_on=None


def upgrade():
    for name,type_ in (('email_verified_at',sa.DateTime(timezone=True)),('email_verified_digest',sa.String(64)),('email_consented_at',sa.DateTime(timezone=True)),('email_authorization_id',sa.Uuid())):
        op.add_column('users',sa.Column(name,type_,nullable=True),schema='stocktracker')
    op.create_check_constraint(op.f('ck_users_email_verification'),'users',"(email_verified_at IS NULL AND email_verified_digest IS NULL) OR (email_verified_at IS NOT NULL AND email_verified_digest IS NOT NULL AND email_verified_digest = encode(sha256(convert_to(email, 'UTF8')), 'hex'))",schema='stocktracker')
    op.create_check_constraint(op.f('ck_users_email_consent'),'users','(email_consented_at IS NULL AND email_authorization_id IS NULL) OR (email_consented_at IS NOT NULL AND email_authorization_id IS NOT NULL AND email_verified_at IS NOT NULL AND email_consented_at >= email_verified_at)',schema='stocktracker')
    for name,type_ in (('email_authorization_id',sa.Uuid()),('email_identity_digest',sa.String(64)),('email_verified_at',sa.DateTime(timezone=True)),('email_consented_at',sa.DateTime(timezone=True))):
        op.add_column('notification_outbox',sa.Column(name,type_,nullable=True),schema='stocktracker')
    op.drop_constraint(op.f('ck_notification_outbox_delivery_state'),'notification_outbox',type_='check',schema='stocktracker')
    op.alter_column('notification_outbox','state',type_=sa.String(13),existing_type=sa.String(9),existing_nullable=False,schema='stocktracker')
    op.create_check_constraint(op.f('ck_notification_outbox_delivery_state'),'notification_outbox',"state IN ('PENDING','RETRY','DELIVERED','FAILED','CANCELED','TEST_ACCEPTED')",schema='stocktracker')
    op.drop_constraint(op.f('ck_notification_outbox_purpose'),'notification_outbox',type_='check',schema='stocktracker')
    op.create_check_constraint(op.f('ck_notification_outbox_purpose'),'notification_outbox',"(channel = 'INTERNAL' AND notification_type = 'RESTOCK' AND event_id IS NOT NULL AND recipient_id IS NOT NULL AND product_id IS NOT NULL AND source_subscription_id IS NOT NULL AND state IN ('PENDING','CANCELED') AND attempt_count = 0 AND last_attempted_at IS NULL AND delivered_at IS NULL AND email_authorization_id IS NULL AND email_identity_digest IS NULL AND email_verified_at IS NULL AND email_consented_at IS NULL) OR (channel = 'EMAIL' AND notification_type = 'RESTOCK' AND event_id IS NOT NULL AND recipient_id IS NOT NULL AND product_id IS NOT NULL AND source_subscription_id IS NOT NULL AND email_authorization_id IS NOT NULL AND email_identity_digest IS NOT NULL AND email_identity_digest ~ '^[0-9a-f]{64}$' AND email_verified_at IS NOT NULL AND email_consented_at IS NOT NULL AND email_verified_at <= email_consented_at AND email_consented_at <= created_at AND state IN ('PENDING','RETRY','FAILED','CANCELED','TEST_ACCEPTED') AND attempt_count BETWEEN 0 AND 3 AND delivered_at IS NULL AND ((state = 'PENDING' AND attempt_count = 0) OR state = 'CANCELED' OR (state IN ('RETRY','FAILED','TEST_ACCEPTED') AND attempt_count > 0))) OR (channel IN ('EMAIL','TELEGRAM') AND notification_type = 'AVAILABILITY_CHANGED' AND event_id IS NULL AND recipient_id IS NULL AND product_id IS NULL AND source_subscription_id IS NULL AND subscription_id IS NOT NULL AND state <> 'TEST_ACCEPTED' AND email_authorization_id IS NULL AND email_identity_digest IS NULL AND email_verified_at IS NULL AND email_consented_at IS NULL)",schema='stocktracker')
    op.drop_constraint(op.f('ck_notification_outbox_detached_canceled'),'notification_outbox',type_='check',schema='stocktracker')
    op.create_check_constraint(op.f('ck_notification_outbox_detached_canceled'),'notification_outbox',"notification_type <> 'RESTOCK' OR subscription_id IS NOT NULL OR state = 'CANCELED' OR (channel = 'EMAIL' AND state IN ('TEST_ACCEPTED','FAILED'))",schema='stocktracker')
    op.create_unique_constraint('uq_notification_outbox_attempt_reference','notification_outbox',['id','channel','notification_type'],schema='stocktracker')
    op.create_table('email_test_attempts',
        sa.Column('id',sa.Uuid(),nullable=False),sa.Column('outbox_id',sa.Uuid(),nullable=False),
        sa.Column('channel',sa.String(8),server_default='EMAIL',nullable=False),
        sa.Column('notification_type',sa.String(20),server_default='RESTOCK',nullable=False),
        sa.Column('attempt_number',sa.Integer(),nullable=False),sa.Column('attempted_at',sa.DateTime(timezone=True),nullable=False),
        sa.Column('outcome',sa.String(32),nullable=False),sa.Column('simulated',sa.Boolean(),server_default=sa.true(),nullable=False),
        sa.PrimaryKeyConstraint('id',name='pk_email_test_attempts'),
        sa.UniqueConstraint('outbox_id','attempt_number',name='uq_email_test_attempts_number'),
        sa.ForeignKeyConstraint(['outbox_id','channel','notification_type'],['stocktracker.notification_outbox.id','stocktracker.notification_outbox.channel','stocktracker.notification_outbox.notification_type'],ondelete='RESTRICT',name='fk_email_test_attempts_email_work'),
        sa.CheckConstraint("channel = 'EMAIL' AND notification_type = 'RESTOCK'",name=op.f('ck_email_test_attempts_purpose')),
        sa.CheckConstraint('attempt_number BETWEEN 1 AND 3',name=op.f('ck_email_test_attempts_number')),
        sa.CheckConstraint("outcome IN ('TEST_ACCEPTED','TEST_RETRYABLE_FAILURE','TEST_PERMANENT_FAILURE','TEST_AMBIGUOUS')",name=op.f('ck_email_test_attempts_outcome')),
        sa.CheckConstraint('simulated',name=op.f('ck_email_test_attempts_simulated')),schema='stocktracker')
    op.execute('REVOKE UPDATE ON stocktracker.email_test_attempts FROM stocktracker_app')


def downgrade():
    raise RuntimeError('Email-test history requires retention review; no automatic destructive downgrade.')
