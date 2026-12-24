"""Stopped-by-default provider execution controls and explicit job provenance.

Revision ID: 20261023_0016
Revises: 20261021_0015
"""
from alembic import op
import sqlalchemy as sa

revision = '20261023_0016'
down_revision = '20261021_0015'
branch_labels = depends_on = None


def upgrade():
    op.create_table('provider_execution_controls',
        sa.Column('provider_id', sa.String(32), nullable=False),
        sa.Column('window_id', sa.Uuid(), nullable=True),
        sa.Column('revision', sa.Uuid(), nullable=False),
        sa.Column('enabled', sa.Boolean(), nullable=False, server_default='false'),
        sa.Column('approved_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('evidence_id', sa.Uuid(), nullable=True),
        sa.Column('source_use_verified', sa.Boolean(), nullable=False, server_default='false'),
        sa.Column('exclusive_account_verified', sa.Boolean(), nullable=False, server_default='false'),
        sa.PrimaryKeyConstraint('provider_id', name='pk_provider_execution_controls'),
        sa.ForeignKeyConstraint(['window_id'], ['stocktracker.provider_quota_windows.id'], ondelete='RESTRICT', name='fk_provider_execution_controls_window_id_provider_quota_windows'),
        sa.CheckConstraint("provider_id IN ('clair','amazon-scraper-api')", name=op.f('ck_provider_execution_controls_provider')),
        sa.CheckConstraint('(approved_at IS NULL OR isfinite(approved_at)) AND (expires_at IS NULL OR isfinite(expires_at))', name=op.f('ck_provider_execution_controls_time')),
        sa.CheckConstraint('NOT enabled OR (window_id IS NOT NULL AND evidence_id IS NOT NULL AND approved_at IS NOT NULL AND expires_at IS NOT NULL AND approved_at < expires_at AND source_use_verified AND exclusive_account_verified)', name=op.f('ck_provider_execution_controls_approval')),
        schema='stocktracker')
    op.execute('REVOKE INSERT,UPDATE,DELETE ON stocktracker.provider_execution_controls FROM stocktracker_app')
    op.create_index('ix_provider_quota_dispatch', 'provider_quota_reservations', ['provider_id','dispatched_at'], schema='stocktracker')
    op.add_column('real_check_jobs', sa.Column('source_origin', sa.String(20), nullable=False, server_default='OFFLINE_FIXTURE'), schema='stocktracker')
    op.drop_constraint(op.f('ck_real_check_jobs_kind'), 'real_check_jobs', type_='check', schema='stocktracker')
    op.create_check_constraint(op.f('ck_real_check_jobs_kind'), 'real_check_jobs', "(kind = 'LIFECYCLE' AND cycle_number = 1 AND state <> 'COMPLETED') OR (kind IN ('OFFLINE_EXECUTION','PROVIDER_EXECUTION') AND state <> 'VALIDATED_OFFLINE')", schema='stocktracker')
    op.create_check_constraint(op.f('ck_real_check_jobs_origin'), 'real_check_jobs', "source_origin = 'OFFLINE_FIXTURE' OR (kind = 'PROVIDER_EXECUTION' AND source_origin = 'NATIVE_HTTPS')", schema='stocktracker')


def downgrade():
    raise RuntimeError('Provider execution evidence requires retention review; automatic destructive downgrade refused.')
