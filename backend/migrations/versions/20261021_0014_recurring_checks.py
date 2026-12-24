"""Retained offline execution cycles, beneficiary snapshots and fenced observations.

Revision ID: 20261021_0014
Revises: 20261021_0013
No seeds, provider activation, observation backfill or data resets.
"""
from alembic import op
import sqlalchemy as sa

revision = '20261021_0014'
down_revision = '20261021_0013'
branch_labels = None
depends_on = None

# Frozen SQL. Revision 0013 remains byte-identical.
JOB_CHECKS = {'state': "state IN ('READY','LEASED','INTENT','VALIDATED_OFFLINE','CANCELED','RECONCILE','COMPLETED')", 'cycle': 'cycle_number > 0', 'kind': "(kind = 'LIFECYCLE' AND cycle_number = 1 AND state <> 'COMPLETED') OR (kind = 'OFFLINE_EXECUTION' AND state <> 'VALIDATED_OFFLINE')", 'generation': 'generation >= 0', 'finite': 'isfinite(created_at) AND (claimed_at IS NULL OR isfinite(claimed_at)) AND (lease_expires_at IS NULL OR isfinite(lease_expires_at)) AND (dispatch_intent_at IS NULL OR isfinite(dispatch_intent_at)) AND (finished_at IS NULL OR (isfinite(finished_at) AND finished_at >= created_at))', 'lease': "(claim_digest IS NULL AND claimed_at IS NULL AND lease_expires_at IS NULL) OR (claim_digest IS NOT NULL AND claim_digest ~ '^[0-9a-f]{64}$' AND claimed_at IS NOT NULL AND lease_expires_at IS NOT NULL AND generation > 0 AND lease_expires_at >= claimed_at + interval '5 seconds' AND lease_expires_at <= claimed_at + interval '300 seconds')", 'sponsor': '(sponsor_id IS NULL AND subscription_id IS NULL AND subscription_updated_at IS NULL AND settings_updated_at IS NULL) OR (sponsor_id IS NOT NULL AND subscription_id IS NOT NULL AND subscription_updated_at IS NOT NULL AND isfinite(subscription_updated_at) AND (settings_updated_at IS NULL OR isfinite(settings_updated_at)))', 'lifecycle': "(state = 'READY' AND claim_digest IS NULL AND dispatch_intent_at IS NULL AND finished_at IS NULL AND sponsor_id IS NULL) OR (state IN ('LEASED','INTENT') AND claim_digest IS NOT NULL AND sponsor_id IS NOT NULL AND finished_at IS NULL AND ((state = 'LEASED' AND dispatch_intent_at IS NULL) OR (state = 'INTENT' AND dispatch_intent_at IS NOT NULL AND dispatch_intent_at >= claimed_at AND dispatch_intent_at < lease_expires_at))) OR (state IN ('VALIDATED_OFFLINE','CANCELED','RECONCILE','COMPLETED') AND claim_digest IS NULL AND finished_at IS NOT NULL AND (dispatch_intent_at IS NULL OR finished_at >= dispatch_intent_at) AND (state NOT IN ('VALIDATED_OFFLINE','COMPLETED') OR (sponsor_id IS NOT NULL AND generation > 0)) AND (state <> 'COMPLETED' OR dispatch_intent_at IS NOT NULL))"}


def upgrade():
    op.add_column('real_check_jobs', sa.Column('cycle_number', sa.BigInteger(), nullable=False, server_default='1'), schema='stocktracker')
    op.add_column('real_check_jobs', sa.Column('kind', sa.String(20), nullable=False, server_default='LIFECYCLE'), schema='stocktracker')
    op.drop_constraint('uq_real_check_jobs_stream', 'real_check_jobs', type_='unique', schema='stocktracker')
    op.create_unique_constraint('uq_real_check_jobs_stream', 'real_check_jobs', ['stream_id','cycle_number'], schema='stocktracker')
    op.create_unique_constraint('uq_real_check_jobs_observation_reference', 'real_check_jobs', ['id','stream_id'], schema='stocktracker')
    for name in ('state','lifecycle'):
        op.drop_constraint(op.f('ck_real_check_jobs_'+name), 'real_check_jobs', type_='check', schema='stocktracker')
    for name in ('state','lifecycle','cycle','kind'):
        op.create_check_constraint(op.f('ck_real_check_jobs_'+name), 'real_check_jobs', JOB_CHECKS[name], schema='stocktracker')
    op.create_index('uq_real_check_jobs_unresolved', 'real_check_jobs', ['stream_id'], unique=True, postgresql_where=sa.text("state IN ('READY','LEASED','INTENT','RECONCILE','VALIDATED_OFFLINE')"), schema='stocktracker')
    op.add_column('stock_check_attempts', sa.Column('real_job_id', sa.Uuid(), nullable=True), schema='stocktracker')
    op.create_unique_constraint('uq_stock_check_attempts_real_job', 'stock_check_attempts', ['real_job_id'], schema='stocktracker')
    op.create_foreign_key('fk_stock_check_attempts_real_job_stream', 'stock_check_attempts', 'real_check_jobs', ['real_job_id','stream_id'], ['id','stream_id'], source_schema='stocktracker', referent_schema='stocktracker', ondelete='RESTRICT')
    op.create_check_constraint(op.f('ck_stock_check_attempts_real_job'), 'stock_check_attempts', 'real_job_id IS NULL OR (stream_id IS NOT NULL AND NOT simulated AND mock_sequence IS NULL)', schema='stocktracker')
    op.create_table('real_check_beneficiaries',
        sa.Column('job_id', sa.Uuid(), nullable=False),
        sa.Column('generation', sa.BigInteger(), nullable=False),
        sa.Column('subscription_id', sa.Uuid(), nullable=False),
        sa.Column('user_id', sa.Uuid(), nullable=False),
        sa.Column('subscription_updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('settings_updated_at', sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint('job_id','generation','subscription_id', name='pk_real_check_beneficiaries'),
        sa.ForeignKeyConstraint(['job_id'], ['stocktracker.real_check_jobs.id'], ondelete='RESTRICT', name='fk_real_check_beneficiaries_job_id_real_check_jobs'),
        sa.CheckConstraint('generation > 0', name=op.f('ck_real_check_beneficiaries_generation')),
        sa.CheckConstraint('isfinite(subscription_updated_at) AND (settings_updated_at IS NULL OR isfinite(settings_updated_at))', name=op.f('ck_real_check_beneficiaries_snapshot_time')),
        schema='stocktracker')
    op.execute('REVOKE UPDATE,DELETE ON stocktracker.real_check_beneficiaries FROM stocktracker_app')
    # Existing job UPDATE-column grants intentionally exclude both new identity columns.


def downgrade():
    raise RuntimeError('Cycle/observation evidence requires retention review; no automatic destructive downgrade.')
