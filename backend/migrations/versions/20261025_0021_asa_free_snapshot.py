"""Explicit ASA local Free-credit snapshot mode; no data or grant rewrites."""
from alembic import op

revision = '20261025_0021'
down_revision = '20261025_0020'
branch_labels = depends_on = None


def upgrade():
    # Frozen expressions: preserve EXACT_ACCOUNT and Clair estimate semantics.
    expression = "evidence_mode = 'EXACT_ACCOUNT' OR (evidence_mode = 'FREE_SINGLE_ESTIMATE' AND provider_id = 'clair' AND billing_unit = 'USD_MICROS' AND unit_cost <= 11500 AND cap = unit_cost AND free_grant = 1000000 AND starts_at = verified_at AND ends_at = verified_until AND ends_at <= starts_at + interval '10 minutes') OR (evidence_mode = 'ASA_FREE_SNAPSHOT' AND provider_id = 'amazon-scraper-api' AND billing_unit = 'LEGACY_UNITS' AND cap = 5 AND unit_cost = 5 AND starts_at = verified_at AND ends_at = verified_until AND ends_at <= starts_at + interval '5 minutes')"
    op.drop_constraint(op.f('ck_provider_quota_windows_evidence_mode'),'provider_quota_windows',schema='stocktracker',type_='check')
    op.create_check_constraint(op.f('ck_provider_quota_windows_evidence_mode'),'provider_quota_windows',expression,schema='stocktracker')


def downgrade():
    raise RuntimeError('Free snapshot evidence must be retained; destructive downgrade refused.')
