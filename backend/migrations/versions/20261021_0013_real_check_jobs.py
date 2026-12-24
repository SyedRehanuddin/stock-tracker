"""Add offline real-check lifecycle slots; no jobs, observations or entitlements seeded.

Revision ID: 20261021_0013
Revises: 20261020_0012
"""
from alembic import op
import sqlalchemy as sa

revision = '20261021_0013'
down_revision = '20261020_0012'
branch_labels = None
depends_on = None

# Frozen literals; do not import evolving application models.
JOB_CHECKS = {'state': "state IN ('READY','LEASED','INTENT','VALIDATED_OFFLINE','CANCELED','RECONCILE')", 'generation': 'generation >= 0', 'finite': 'isfinite(created_at) AND (claimed_at IS NULL OR isfinite(claimed_at)) AND (lease_expires_at IS NULL OR isfinite(lease_expires_at)) AND (dispatch_intent_at IS NULL OR isfinite(dispatch_intent_at)) AND (finished_at IS NULL OR (isfinite(finished_at) AND finished_at >= created_at))', 'lease': "(claim_digest IS NULL AND claimed_at IS NULL AND lease_expires_at IS NULL) OR (claim_digest IS NOT NULL AND claim_digest ~ '^[0-9a-f]{64}$' AND claimed_at IS NOT NULL AND lease_expires_at IS NOT NULL AND generation > 0 AND lease_expires_at >= claimed_at + interval '5 seconds' AND lease_expires_at <= claimed_at + interval '300 seconds')", 'sponsor': '(sponsor_id IS NULL AND subscription_id IS NULL AND subscription_updated_at IS NULL AND settings_updated_at IS NULL) OR (sponsor_id IS NOT NULL AND subscription_id IS NOT NULL AND subscription_updated_at IS NOT NULL AND isfinite(subscription_updated_at) AND (settings_updated_at IS NULL OR isfinite(settings_updated_at)))', 'lifecycle': "(state = 'READY' AND claim_digest IS NULL AND dispatch_intent_at IS NULL AND finished_at IS NULL AND sponsor_id IS NULL) OR (state IN ('LEASED','INTENT') AND claim_digest IS NOT NULL AND sponsor_id IS NOT NULL AND finished_at IS NULL AND ((state = 'LEASED' AND dispatch_intent_at IS NULL) OR (state = 'INTENT' AND dispatch_intent_at IS NOT NULL AND dispatch_intent_at >= claimed_at AND dispatch_intent_at < lease_expires_at))) OR (state IN ('VALIDATED_OFFLINE','CANCELED','RECONCILE') AND claim_digest IS NULL AND finished_at IS NOT NULL AND (dispatch_intent_at IS NULL OR finished_at >= dispatch_intent_at) AND (state <> 'VALIDATED_OFFLINE' OR (sponsor_id IS NOT NULL AND generation > 0)))"}


def upgrade():
    op.add_column('users', sa.Column('real_check_turn', sa.BigInteger(), nullable=False, server_default='0'), schema='stocktracker')
    op.create_check_constraint(op.f('ck_users_real_check_turn'), 'users', 'real_check_turn >= 0', schema='stocktracker')
    op.create_index('ix_users_real_check_turn', 'users', ['real_check_turn', 'id'], schema='stocktracker')
    op.create_table('real_check_jobs',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('stream_id', sa.Uuid(), nullable=False),
        sa.Column('request_id', sa.Uuid(), nullable=False),
        sa.Column('state', sa.String(20), nullable=False),
        sa.Column('generation', sa.BigInteger(), nullable=False, server_default='0'),
        sa.Column('claim_digest', sa.String(64), nullable=True),
        *(sa.Column(name, sa.DateTime(timezone=True), nullable=True) for name in
          ('claimed_at','lease_expires_at','dispatch_intent_at','finished_at','subscription_updated_at','settings_updated_at')),
        sa.Column('sponsor_id', sa.Uuid(), nullable=True),
        sa.Column('subscription_id', sa.Uuid(), nullable=True),
        sa.PrimaryKeyConstraint('id', name='pk_real_check_jobs'),
        sa.ForeignKeyConstraint(['stream_id'], ['stocktracker.observation_streams.id'], ondelete='RESTRICT', name='fk_real_check_jobs_stream_id_observation_streams'),
        sa.UniqueConstraint('stream_id', name='uq_real_check_jobs_stream'),
        sa.UniqueConstraint('request_id', name='uq_real_check_jobs_request'),
        sa.UniqueConstraint('claim_digest', name='uq_real_check_jobs_claim'),
        *(sa.CheckConstraint(sql, name=op.f('ck_real_check_jobs_' + name)) for name, sql in JOB_CHECKS.items()),
        schema='stocktracker')
    op.create_index('ix_real_check_jobs_state_expiry', 'real_check_jobs', ['state','lease_expires_at','id'], schema='stocktracker')
    op.execute('REVOKE UPDATE,DELETE ON stocktracker.real_check_jobs FROM stocktracker_app')
    op.execute('GRANT UPDATE (state,generation,claim_digest,claimed_at,lease_expires_at,dispatch_intent_at,finished_at,sponsor_id,subscription_id,subscription_updated_at,settings_updated_at) ON stocktracker.real_check_jobs TO stocktracker_app')


def downgrade():
    raise RuntimeError('Job/request evidence requires retention review; no automatic destructive downgrade.')
