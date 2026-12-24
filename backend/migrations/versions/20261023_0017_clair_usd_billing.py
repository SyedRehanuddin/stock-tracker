"""Explicit USD units; preserve every pre-existing legacy debit unchanged.

Revision ID: 20261023_0017
Revises: 20261023_0016
No account window, balance conversion, approval, refund or entitlement seeds.
"""
from alembic import op
import sqlalchemy as sa

revision = '20261023_0017'
down_revision = '20261023_0016'
branch_labels = depends_on = None

PROVIDER_COST = "(billing_unit = 'LEGACY_UNITS' AND ((provider_id = 'amazon-scraper-api' AND unit_cost = 5 AND free_grant <= 5000) OR (provider_id = 'clair' AND unit_cost = 1 AND free_grant <= 200))) OR (billing_unit = 'USD_MICROS' AND provider_id = 'clair' AND unit_cost > 0 AND free_grant <= 1000000)"


def upgrade():
    for table in ('provider_quota_windows','provider_quota_reservations'):
        op.add_column(table,sa.Column('billing_unit',sa.String(16),nullable=False,
            server_default='LEGACY_UNITS'),schema='stocktracker')
    op.drop_constraint(op.f('ck_provider_quota_windows_provider_cost'),
        'provider_quota_windows',type_='check',schema='stocktracker')
    op.create_check_constraint(op.f('ck_provider_quota_windows_provider_cost'),
        'provider_quota_windows',PROVIDER_COST,schema='stocktracker')
    op.create_unique_constraint('uq_provider_quota_windows_billing_reference',
        'provider_quota_windows',['id','provider_id','unit_cost','billing_unit'],schema='stocktracker')
    op.create_foreign_key('fk_provider_quota_reservations_billing','provider_quota_reservations',
        'provider_quota_windows',['window_id','provider_id','units','billing_unit'],
        ['id','provider_id','unit_cost','billing_unit'],source_schema='stocktracker',
        referent_schema='stocktracker',ondelete='RESTRICT')


def downgrade():
    raise RuntimeError('Billing history requires retention review; automatic destructive downgrade refused.')
