"""Add hash-only offline account proof tables; existing accounts remain unchanged."""
from alembic import op
import sqlalchemy as sa

revision = '20261029_0025'
down_revision = '20261028_0024'
branch_labels = depends_on = None


def upgrade():
    op.create_table('account_recovery_challenges',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('user_id', sa.Uuid(), nullable=False),
        sa.Column('purpose', sa.String(32), nullable=False),
        sa.Column('token_digest', sa.String(64), nullable=False),
        sa.Column('email_digest', sa.String(64), nullable=False),
        sa.Column('credential_digest', sa.String(64), nullable=False),
        sa.Column('origin', sa.String(32), nullable=False),
        sa.Column('state', sa.String(32), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('consumed_at', sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint('id', name='pk_account_recovery_challenges'),
        sa.ForeignKeyConstraint(['user_id'], ['stocktracker.users.id'], ondelete='RESTRICT', name='fk_account_recovery_challenges_user_id_users'),
        sa.UniqueConstraint('token_digest', name='uq_account_recovery_challenges_token_digest'),
        sa.CheckConstraint("purpose IN ('VERIFY_EMAIL','RESET_PASSWORD')", name=op.f('ck_account_recovery_challenges_purpose')),
        sa.CheckConstraint("token_digest ~ '^[0-9a-f]{64}$' AND email_digest ~ '^[0-9a-f]{64}$' AND credential_digest ~ '^[0-9a-f]{64}$'", name=op.f('ck_account_recovery_challenges_digests')),
        sa.CheckConstraint("origin = 'OFFLINE_FIXTURE'", name=op.f('ck_account_recovery_challenges_offline_only')),
        sa.CheckConstraint("state IN ('PENDING','FICTIONAL_ACCEPTED','REJECTED','UNCERTAIN','CONSUMED','SUPERSEDED')", name=op.f('ck_account_recovery_challenges_state')),
        sa.CheckConstraint("expires_at > created_at AND expires_at <= created_at + interval '15 minutes'", name=op.f('ck_account_recovery_challenges_expiry')),
        sa.CheckConstraint("(state = 'CONSUMED' AND consumed_at IS NOT NULL AND consumed_at >= created_at AND consumed_at < expires_at) OR (state <> 'CONSUMED' AND consumed_at IS NULL)", name=op.f('ck_account_recovery_challenges_consumption')), schema='stocktracker')
    op.create_index('ix_account_recovery_owner_purpose', 'account_recovery_challenges', ['user_id', 'purpose'], schema='stocktracker')
    op.create_index('ix_account_recovery_expires', 'account_recovery_challenges', ['expires_at'], schema='stocktracker')
    op.create_table('account_email_proofs',
        sa.Column('user_id', sa.Uuid(), nullable=False),
        sa.Column('email_digest', sa.String(64), nullable=False),
        sa.Column('verified_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('origin', sa.String(32), nullable=False),
        sa.PrimaryKeyConstraint('user_id', name='pk_account_email_proofs'),
        sa.ForeignKeyConstraint(['user_id'], ['stocktracker.users.id'], ondelete='RESTRICT', name='fk_account_email_proofs_user_id_users'),
        sa.CheckConstraint("email_digest ~ '^[0-9a-f]{64}$'", name=op.f('ck_account_email_proofs_digest')),
        sa.CheckConstraint("origin = 'OFFLINE_FIXTURE'", name=op.f('ck_account_email_proofs_offline_only')), schema='stocktracker')


def downgrade():
    raise RuntimeError('Automatic destructive downgrade is forbidden; review retained account evidence.')
