"""Extend retained eligibility provenance, never delivery permission or funding."""
from alembic import op

revision = '20261025_0019'
down_revision = '20261024_0018'
branch_labels = depends_on = None


def upgrade():
    op.drop_constraint(op.f('ck_tracking_alert_decisions_offline_only'), 'tracking_alert_decisions', schema='stocktracker', type_='check')
    op.create_check_constraint(op.f('ck_tracking_alert_decisions_offline_only'), 'tracking_alert_decisions',
        "origin IN ('OFFLINE_FIXTURE','NATIVE_HTTPS') AND NOT delivery_allowed", schema='stocktracker')


def downgrade():
    raise RuntimeError('Native decision evidence requires retention review; destructive downgrade refused.')
