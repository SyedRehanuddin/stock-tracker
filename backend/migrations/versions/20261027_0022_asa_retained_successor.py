"""Append-only ASA successor bindings; preserve unresolved predecessor evidence."""
from alembic import op
import sqlalchemy as sa

revision='20261027_0022'
down_revision='20261025_0021'
branch_labels=depends_on=None


def upgrade():
    for name in ('asa_retained_job_id','asa_retained_debit_id','asa_stopped_revision'):
        op.add_column('provider_quota_windows',sa.Column(name,sa.Uuid(),nullable=True),schema='stocktracker')
    op.create_foreign_key('fk_quota_asa_retained_job','provider_quota_windows','real_check_jobs',
        ['asa_retained_job_id'],['id'],source_schema='stocktracker',referent_schema='stocktracker',ondelete='RESTRICT')
    op.create_foreign_key('fk_quota_asa_retained_debit','provider_quota_windows','provider_quota_reservations',
        ['asa_retained_debit_id'],['id'],source_schema='stocktracker',referent_schema='stocktracker',ondelete='RESTRICT')
    op.create_unique_constraint('uq_provider_quota_windows_asa_successor','provider_quota_windows',
        ['asa_retained_job_id'],schema='stocktracker')
    op.create_check_constraint(op.f('ck_provider_quota_windows_asa_successor'),'provider_quota_windows',
        "(asa_retained_job_id IS NULL AND asa_retained_debit_id IS NULL AND asa_stopped_revision IS NULL) OR (asa_retained_job_id IS NOT NULL AND asa_retained_debit_id IS NOT NULL AND asa_stopped_revision IS NOT NULL AND provider_id = 'amazon-scraper-api' AND evidence_mode = 'ASA_FREE_SNAPSHOT' AND billing_unit = 'LEGACY_UNITS' AND cap = 5 AND unit_cost = 5 AND verified_remaining >= 10)",schema='stocktracker')
    op.add_column('real_check_jobs',sa.Column('asa_successor_of',sa.Uuid(),nullable=True),schema='stocktracker')
    op.create_foreign_key('fk_real_check_jobs_asa_successor','real_check_jobs','real_check_jobs',
        ['asa_successor_of'],['id'],source_schema='stocktracker',referent_schema='stocktracker',ondelete='RESTRICT')
    op.create_unique_constraint('uq_real_check_jobs_asa_successor','real_check_jobs',['asa_successor_of'],schema='stocktracker')
    op.create_check_constraint(op.f('ck_real_check_jobs_asa_successor'),'real_check_jobs',
        "asa_successor_of IS NULL OR (kind = 'PROVIDER_EXECUTION' AND cycle_number = 3 AND asa_successor_of <> id)",schema='stocktracker')
    unresolved="(state IN ('READY','LEASED','INTENT','RECONCILE','VALIDATED_OFFLINE'))"
    op.drop_index('uq_real_check_jobs_unresolved',table_name='real_check_jobs',schema='stocktracker')
    op.create_index('uq_real_check_jobs_unresolved','real_check_jobs',['stream_id'],unique=True,
        schema='stocktracker',postgresql_where=sa.text(unresolved+' AND asa_successor_of IS NULL'))
    op.create_index('uq_real_check_jobs_asa_unresolved','real_check_jobs',['stream_id'],unique=True,
        schema='stocktracker',postgresql_where=sa.text(unresolved+' AND asa_successor_of IS NOT NULL'))


def downgrade():
    raise RuntimeError('Retained uncertain debit and successor audit bindings forbid destructive downgrade.')
