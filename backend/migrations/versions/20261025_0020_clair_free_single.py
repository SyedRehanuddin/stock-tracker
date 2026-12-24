"""Persist estimated Free-only single-attempt evidence, never fund an account."""
import sqlalchemy as sa
from alembic import op

revision = '20261025_0020'
down_revision = '20261025_0019'
branch_labels = depends_on = None


def upgrade():
    op.add_column('provider_quota_windows', sa.Column('evidence_mode', sa.String(24),
        nullable=False, server_default='EXACT_ACCOUNT'), schema='stocktracker')
    op.create_check_constraint(op.f('ck_provider_quota_windows_evidence_mode'), 'provider_quota_windows',
        "evidence_mode = 'EXACT_ACCOUNT' OR (evidence_mode = 'FREE_SINGLE_ESTIMATE' AND provider_id = 'clair' AND billing_unit = 'USD_MICROS' AND unit_cost <= 11500 AND cap = unit_cost AND free_grant = 1000000 AND starts_at = verified_at AND ends_at = verified_until AND ends_at <= starts_at + interval '10 minutes')",
        schema='stocktracker')


def downgrade():
    raise RuntimeError('Billing evidence must be retained; destructive downgrade refused.')
