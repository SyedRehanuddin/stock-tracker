"""Durable mock sequence and exact optional provider price, no new tables.

Revision ID: 20261017_0004
Revises: 20261017_0003
"""
from alembic import op,context
import sqlalchemy as sa

revision='20261017_0004'
down_revision='20261017_0003'
branch_labels=None
depends_on=None


def upgrade():
    op.add_column('stock_check_attempts',sa.Column('mock_sequence',sa.BigInteger(),nullable=True),schema='stocktracker')
    op.add_column('stock_check_attempts',sa.Column('price_amount',sa.Numeric(),nullable=True),schema='stocktracker')
    op.add_column('stock_check_attempts',sa.Column('price_currency',sa.String(3),nullable=True),schema='stocktracker')
    op.create_check_constraint(op.f('ck_stock_check_attempts_mock_sequence'),'stock_check_attempts',
        "mock_sequence IS NULL OR (mock_sequence > 0 AND provider_id = 'mock-stock' AND simulated)",schema='stocktracker')
    op.create_check_constraint(op.f('ck_stock_check_attempts_price'),'stock_check_attempts',
        "(price_amount IS NULL AND price_currency IS NULL) OR (price_amount IS NOT NULL AND price_currency IS NOT NULL AND price_amount >= 0 AND price_amount::text NOT IN ('NaN','Infinity','-Infinity') AND price_currency ~ '^[A-Z]{3}$' AND availability IN ('AVAILABLE','UNAVAILABLE'))",schema='stocktracker')
    op.create_index('uq_stock_check_attempts_product_sequence','stock_check_attempts',
        ['product_id',sa.text('mock_sequence DESC NULLS LAST')],unique=True,schema='stocktracker')


def downgrade():
    if context.is_offline_mode() or op.get_bind().scalar(sa.text('SELECT current_database()'))!='stocktracker_v2_test':
        raise RuntimeError('Downgrade is restricted to the isolated test database.')
    op.drop_index('uq_stock_check_attempts_product_sequence',table_name='stock_check_attempts',schema='stocktracker')
    for name in ('ck_stock_check_attempts_price','ck_stock_check_attempts_mock_sequence'):
        op.drop_constraint(name,'stock_check_attempts',type_='check',schema='stocktracker')
    for name in ('price_currency','price_amount','mock_sequence'):op.drop_column('stock_check_attempts',name,schema='stocktracker')
