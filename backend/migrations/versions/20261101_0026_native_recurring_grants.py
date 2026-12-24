"""Permit a separate finite native Clair authority; creates no authority or work."""
from alembic import op

revision='20261101_0026'
down_revision='20261029_0025'
branch_labels=depends_on=None


def upgrade():
    op.drop_constraint(op.f('ck_monitoring_grants_offline_only'),'monitoring_grants',schema='stocktracker',type_='check')
    op.create_check_constraint(op.f('ck_monitoring_grants_offline_only'),'monitoring_grants',
        "provider_id = 'clair' AND source_origin IN ('OFFLINE_FIXTURE','NATIVE_HTTPS')",schema='stocktracker')


def downgrade():
    raise RuntimeError('Retained native consent and attempt evidence prohibits automatic downgrade.')
