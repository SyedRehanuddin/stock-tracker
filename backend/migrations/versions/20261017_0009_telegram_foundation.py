"""Frozen Telegram TEST_ONLY foundation. Revision 0009, revises 0008."""
from alembic import op
import sqlalchemy as sa
revision='20261017_0009'
down_revision='20261017_0008'
branch_labels=None
depends_on=None


def upgrade():
    op.create_table('telegram_link_challenges',
        sa.Column('user_id',sa.Uuid(),nullable=False),
        sa.Column('digest',sa.String(64),nullable=False),
        sa.Column('created_at',sa.DateTime(timezone=True),nullable=False),
        sa.Column('expires_at',sa.DateTime(timezone=True),nullable=False),
        sa.Column('window_started_at',sa.DateTime(timezone=True),nullable=False),
        sa.Column('issues',sa.Integer(),nullable=False),
        sa.Column('state',sa.String(8),nullable=False),
        sa.CheckConstraint("digest ~ '^[0-9a-f]{64}$'",name=op.f('ck_telegram_link_challenges_digest')),
        sa.CheckConstraint("expires_at = created_at + interval '10 minutes'",name=op.f('ck_telegram_link_challenges_expiry')),
        sa.CheckConstraint('issues BETWEEN 1 AND 5 AND window_started_at <= created_at',name=op.f('ck_telegram_link_challenges_issuance')),
        sa.CheckConstraint("state IN ('PENDING','CONSUMED','FAILED','CANCELED')",name=op.f('ck_telegram_link_challenges_state')),
        sa.ForeignKeyConstraint(['user_id'],['stocktracker.users.id'],ondelete='RESTRICT',name='fk_telegram_link_challenges_user_id_users'),
        sa.PrimaryKeyConstraint('user_id',name='pk_telegram_link_challenges'),
        sa.UniqueConstraint('digest',name='uq_telegram_link_challenges_digest'),
        schema='stocktracker')
    op.create_table('telegram_bindings',
        sa.Column('user_id',sa.Uuid(),nullable=False),
        sa.Column('telegram_user',sa.String(26),nullable=False),
        sa.Column('private_chat',sa.String(26),nullable=False),
        sa.Column('chat_type',sa.String(7),nullable=False),
        sa.Column('provenance',sa.String(9),nullable=False),
        sa.Column('proof_update_id',sa.Uuid(),nullable=False),
        sa.Column('verified_at',sa.DateTime(timezone=True),nullable=False),
        sa.Column('revoked_at',sa.DateTime(timezone=True),nullable=True),
        sa.Column('consented_at',sa.DateTime(timezone=True),nullable=True),
        sa.Column('authorization_id',sa.Uuid(),nullable=True),
        sa.Column('id',sa.Uuid(),nullable=False),
        sa.CheckConstraint('(consented_at IS NULL AND authorization_id IS NULL) OR (consented_at IS NOT NULL AND authorization_id IS NOT NULL AND consented_at >= verified_at)',name=op.f('ck_telegram_bindings_consent')),
        sa.CheckConstraint("telegram_user ~ '^TEST_USER_[1-9][0-9]{0,15}$' AND private_chat ~ '^TEST_CHAT_[1-9][0-9]{0,15}$' AND length(telegram_user) <= 26 AND length(private_chat) <= 26",name=op.f('ck_telegram_bindings_fictional_identity')),
        sa.CheckConstraint('substring(telegram_user from 11)::numeric <= 4503599627370495 AND substring(private_chat from 11)::numeric <= 4503599627370495',name=op.f('ck_telegram_bindings_identity_bounds')),
        sa.CheckConstraint("provenance = 'TEST_ONLY' AND chat_type = 'private'",name=op.f('ck_telegram_bindings_provenance')),
        sa.CheckConstraint('revoked_at IS NULL OR revoked_at >= verified_at',name=op.f('ck_telegram_bindings_revocation')),
        sa.ForeignKeyConstraint(['user_id'],['stocktracker.users.id'],ondelete='RESTRICT',name='fk_telegram_bindings_user_id_users'),
        sa.PrimaryKeyConstraint('id',name='pk_telegram_bindings'),
        sa.UniqueConstraint('id','user_id',name='uq_telegram_bindings_owner'),
        sa.UniqueConstraint('proof_update_id',name='uq_telegram_bindings_proof'),
        schema='stocktracker')
    op.create_index('uq_telegram_bindings_active_account','telegram_bindings',['user_id'],unique=True,schema='stocktracker',postgresql_where=sa.text('revoked_at IS NULL'))
    op.create_index('uq_telegram_bindings_active_chat','telegram_bindings',['private_chat'],unique=True,schema='stocktracker',postgresql_where=sa.text('revoked_at IS NULL'))
    op.create_index('uq_telegram_bindings_active_identity','telegram_bindings',['telegram_user'],unique=True,schema='stocktracker',postgresql_where=sa.text('revoked_at IS NULL'))
    op.add_column('notification_outbox',sa.Column('telegram_binding_id',sa.Uuid(),nullable=True),schema='stocktracker')
    op.add_column('notification_outbox',sa.Column('telegram_authorization_id',sa.Uuid(),nullable=True),schema='stocktracker')
    op.add_column('notification_outbox',sa.Column('telegram_provenance',sa.String(9),nullable=True),schema='stocktracker')
    op.drop_constraint(op.f('ck_notification_outbox_purpose'),'notification_outbox',type_='check',schema='stocktracker')
    op.create_check_constraint(op.f('ck_notification_outbox_purpose'),'notification_outbox',"((channel = 'INTERNAL' AND notification_type = 'RESTOCK' AND event_id IS NOT NULL AND recipient_id IS NOT NULL AND product_id IS NOT NULL AND source_subscription_id IS NOT NULL AND state IN ('PENDING','CANCELED') AND attempt_count = 0 AND last_attempted_at IS NULL AND delivered_at IS NULL AND email_authorization_id IS NULL AND email_identity_digest IS NULL AND email_verified_at IS NULL AND email_consented_at IS NULL) OR (channel = 'EMAIL' AND notification_type = 'RESTOCK' AND event_id IS NOT NULL AND recipient_id IS NOT NULL AND product_id IS NOT NULL AND source_subscription_id IS NOT NULL AND email_authorization_id IS NOT NULL AND email_identity_digest IS NOT NULL AND email_identity_digest ~ '^[0-9a-f]{64}$' AND email_verified_at IS NOT NULL AND email_consented_at IS NOT NULL AND email_verified_at <= email_consented_at AND email_consented_at <= created_at AND state IN ('PENDING','RETRY','FAILED','CANCELED','TEST_ACCEPTED') AND attempt_count BETWEEN 0 AND 3 AND delivered_at IS NULL AND ((state = 'PENDING' AND attempt_count = 0) OR state = 'CANCELED' OR (state IN ('RETRY','FAILED','TEST_ACCEPTED') AND attempt_count > 0))) OR (channel IN ('EMAIL','TELEGRAM') AND notification_type = 'AVAILABILITY_CHANGED' AND event_id IS NULL AND recipient_id IS NULL AND product_id IS NULL AND source_subscription_id IS NULL AND subscription_id IS NOT NULL AND state <> 'TEST_ACCEPTED' AND email_authorization_id IS NULL AND email_identity_digest IS NULL AND email_verified_at IS NULL AND email_consented_at IS NULL)) AND (telegram_binding_id IS NULL AND telegram_authorization_id IS NULL AND telegram_provenance IS NULL) OR (channel = 'TELEGRAM' AND notification_type = 'RESTOCK' AND event_id IS NOT NULL AND recipient_id IS NOT NULL AND product_id IS NOT NULL AND source_subscription_id IS NOT NULL AND telegram_binding_id IS NOT NULL AND telegram_authorization_id IS NOT NULL AND telegram_provenance IS NOT NULL AND telegram_provenance = 'TEST_ONLY' AND email_authorization_id IS NULL AND email_identity_digest IS NULL AND email_verified_at IS NULL AND email_consented_at IS NULL AND state IN ('PENDING','CANCELED','TEST_ACCEPTED','FAILED') AND delivered_at IS NULL AND ((state = 'PENDING' AND attempt_count = 0) OR (state IN ('TEST_ACCEPTED','FAILED') AND attempt_count = 1) OR (state = 'CANCELED' AND attempt_count = 0)))",schema='stocktracker')
    op.drop_constraint(op.f('ck_notification_outbox_detached_canceled'),'notification_outbox',type_='check',schema='stocktracker')
    op.create_check_constraint(op.f('ck_notification_outbox_detached_canceled'),'notification_outbox',"notification_type <> 'RESTOCK' OR subscription_id IS NOT NULL OR state = 'CANCELED' OR (channel IN ('EMAIL','TELEGRAM') AND state IN ('TEST_ACCEPTED','FAILED'))",schema='stocktracker')
    op.create_foreign_key('fk_notification_outbox_telegram_owner','notification_outbox','telegram_bindings',['telegram_binding_id','recipient_id'],['id','user_id'],source_schema='stocktracker',referent_schema='stocktracker',ondelete='RESTRICT')


def downgrade():
    raise RuntimeError('Telegram identity history requires retention review; no automatic destructive downgrade.')
