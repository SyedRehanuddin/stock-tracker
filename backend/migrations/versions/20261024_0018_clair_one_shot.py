"""Finite owner-bound authorization; no data, funding or execution is seeded."""
from alembic import op
import sqlalchemy as sa

revision='20261024_0018'
down_revision='20261023_0017'
branch_labels=depends_on=None


def upgrade():
    op.create_table('clair_one_shot_authorizations',
        sa.Column('job_id',sa.Uuid(),nullable=False),
        *(sa.Column(name,sa.Uuid(),nullable=False) for name in
          ('owner_id','subscription_id','window_id','approval_revision','evidence_id')),
        *(sa.Column(name,sa.DateTime(timezone=True),nullable=name in {'settings_updated_at','consented_at'}) for name in
          ('approved_at','expires_at','subscription_updated_at','settings_updated_at','consented_at')),
        sa.PrimaryKeyConstraint('job_id',name='pk_clair_one_shot_authorizations'),
        sa.ForeignKeyConstraint(['job_id'],['stocktracker.real_check_jobs.id'],ondelete='RESTRICT',name='fk_clair_one_shot_job'),
        sa.ForeignKeyConstraint(['window_id'],['stocktracker.provider_quota_windows.id'],ondelete='RESTRICT',name='fk_clair_one_shot_window'),
        sa.CheckConstraint("isfinite(approved_at) AND isfinite(expires_at) AND approved_at < expires_at AND expires_at <= approved_at + interval '10 minutes'",name=op.f('ck_clair_one_shot_authorizations_finite')),
        sa.CheckConstraint('consented_at IS NULL OR (isfinite(consented_at) AND approved_at <= consented_at AND consented_at < expires_at)',name=op.f('ck_clair_one_shot_authorizations_consent')),
        sa.CheckConstraint('isfinite(subscription_updated_at) AND (settings_updated_at IS NULL OR isfinite(settings_updated_at))',name=op.f('ck_clair_one_shot_authorizations_snapshots')),
        schema='stocktracker')
    op.execute('REVOKE INSERT,UPDATE,DELETE ON stocktracker.clair_one_shot_authorizations FROM stocktracker_app')
    op.execute('GRANT UPDATE(consented_at) ON stocktracker.clair_one_shot_authorizations TO stocktracker_app')


def downgrade():
    raise RuntimeError('One-shot evidence requires retention review; automatic destructive downgrade refused.')
