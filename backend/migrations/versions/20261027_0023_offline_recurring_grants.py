"""Add finite offline recurring consent; no plan, funding or job is provisioned."""
from alembic import op
import sqlalchemy as sa

revision='20261027_0023'
down_revision='20261027_0022'
branch_labels=depends_on=None


def upgrade():
    op.create_table('monitoring_grants',
        sa.Column('id',sa.Uuid(),nullable=False),sa.Column('owner_id',sa.Uuid(),nullable=False),
        sa.Column('subscription_id',sa.Uuid(),nullable=False),sa.Column('stream_id',sa.Uuid(),nullable=False),
        sa.Column('window_id',sa.Uuid(),nullable=False),sa.Column('approval_revision',sa.Uuid(),nullable=False),
        sa.Column('evidence_id',sa.Uuid(),nullable=False),
        sa.Column('provider_id',sa.String(32),server_default='clair',nullable=False),
        sa.Column('source_origin',sa.String(32),server_default='OFFLINE_FIXTURE',nullable=False),
        sa.Column('approved_at',sa.DateTime(timezone=True),nullable=False),sa.Column('expires_at',sa.DateTime(timezone=True),nullable=False),
        sa.Column('max_checks',sa.Integer(),nullable=False),sa.Column('interval_seconds',sa.Integer(),nullable=False),
        sa.Column('unit_cost',sa.Integer(),nullable=False),sa.Column('subscription_updated_at',sa.DateTime(timezone=True),nullable=False),
        sa.Column('settings_updated_at',sa.DateTime(timezone=True)),sa.Column('consented_at',sa.DateTime(timezone=True)),
        sa.Column('revoked_at',sa.DateTime(timezone=True)),
        sa.PrimaryKeyConstraint('id',name='pk_monitoring_grants'),
        sa.ForeignKeyConstraint(['stream_id'],['stocktracker.observation_streams.id'],ondelete='RESTRICT',name='fk_monitoring_grants_stream_id_observation_streams'),
        sa.ForeignKeyConstraint(['window_id'],['stocktracker.provider_quota_windows.id'],ondelete='RESTRICT',name='fk_monitoring_grants_window_id_provider_quota_windows'),
        sa.UniqueConstraint('window_id','owner_id','subscription_id','stream_id',name='uq_monitoring_grants_plan'),
        sa.CheckConstraint("provider_id = 'clair' AND source_origin = 'OFFLINE_FIXTURE'",name=op.f('ck_monitoring_grants_offline_only')),
        sa.CheckConstraint("isfinite(approved_at) AND isfinite(expires_at) AND approved_at < expires_at AND expires_at <= approved_at + interval '10 minutes'",name=op.f('ck_monitoring_grants_finite')),
        sa.CheckConstraint('max_checks BETWEEN 1 AND 3 AND interval_seconds BETWEEN 90 AND 300 AND unit_cost BETWEEN 1 AND 11500',name=op.f('ck_monitoring_grants_limits')),
        sa.CheckConstraint('consented_at IS NULL OR (isfinite(consented_at) AND approved_at <= consented_at AND consented_at < expires_at)',name=op.f('ck_monitoring_grants_consent')),
        sa.CheckConstraint('revoked_at IS NULL OR (isfinite(revoked_at) AND revoked_at >= approved_at)',name=op.f('ck_monitoring_grants_revocation')),
        sa.CheckConstraint('isfinite(subscription_updated_at) AND (settings_updated_at IS NULL OR isfinite(settings_updated_at))',name=op.f('ck_monitoring_grants_snapshots')),
        schema='stocktracker')
    op.create_index('ix_monitoring_grants_owner','monitoring_grants',['owner_id','subscription_id','approved_at','id'],schema='stocktracker')
    op.create_table('monitoring_grant_jobs',sa.Column('job_id',sa.Uuid(),nullable=False),
        sa.Column('grant_id',sa.Uuid(),nullable=False),sa.Column('ordinal',sa.Integer(),nullable=False),
        sa.PrimaryKeyConstraint('job_id',name='pk_monitoring_grant_jobs'),
        sa.ForeignKeyConstraint(['job_id'],['stocktracker.real_check_jobs.id'],ondelete='RESTRICT',name='fk_monitoring_grant_jobs_job_id_real_check_jobs'),
        sa.ForeignKeyConstraint(['grant_id'],['stocktracker.monitoring_grants.id'],ondelete='RESTRICT',name='fk_monitoring_grant_jobs_grant_id_monitoring_grants'),
        sa.UniqueConstraint('grant_id','ordinal',name='uq_monitoring_grant_jobs_slot'),
        sa.CheckConstraint('ordinal BETWEEN 1 AND 3',name=op.f('ck_monitoring_grant_jobs_slot')),schema='stocktracker')
    op.execute('REVOKE ALL ON stocktracker.monitoring_grants,stocktracker.monitoring_grant_jobs FROM stocktracker_app')
    op.execute('GRANT SELECT ON stocktracker.monitoring_grants,stocktracker.monitoring_grant_jobs TO stocktracker_app')
    op.execute('GRANT UPDATE (consented_at,revoked_at) ON stocktracker.monitoring_grants TO stocktracker_app')


def downgrade():
    raise RuntimeError('Recurring consent and attempt audit records prohibit destructive downgrade.')
