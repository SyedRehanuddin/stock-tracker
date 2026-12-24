"""Durable fairness and infrastructure retry state; no new tables.

Revision ID: 20261017_0005
Revises: 20261017_0004
"""
from alembic import op,context
import sqlalchemy as sa
revision='20261017_0005'
down_revision='20261017_0004'
branch_labels=None
depends_on=None


def upgrade():
    op.add_column('users',sa.Column('scheduler_turn',sa.BigInteger(),server_default='0',nullable=False),schema='stocktracker')
    op.create_check_constraint(op.f('ck_users_scheduler_turn'),'users','scheduler_turn >= 0',schema='stocktracker')
    op.create_index('ix_users_scheduler_turn','users',['scheduler_turn','id'],schema='stocktracker')
    op.add_column('products',sa.Column('scheduler_failures',sa.Integer(),server_default='0',nullable=False),schema='stocktracker')
    op.add_column('products',sa.Column('scheduler_retry_at',sa.DateTime(timezone=True),nullable=True),schema='stocktracker')
    op.create_check_constraint(op.f('ck_products_scheduler_retry'),'products',
        "scheduler_failures BETWEEN 0 AND 6 AND ((scheduler_failures = 0 AND scheduler_retry_at IS NULL) OR (scheduler_failures > 0 AND scheduler_retry_at IS NOT NULL))",schema='stocktracker')


def downgrade():
    if context.is_offline_mode() or op.get_bind().scalar(sa.text('SELECT current_database()'))!='stocktracker_v2_test':
        raise RuntimeError('Downgrade is restricted to the isolated test database.')
    op.drop_constraint(op.f('ck_products_scheduler_retry'),'products',type_='check',schema='stocktracker')
    op.drop_column('products','scheduler_retry_at',schema='stocktracker')
    op.drop_column('products','scheduler_failures',schema='stocktracker')
    op.drop_index('ix_users_scheduler_turn',table_name='users',schema='stocktracker')
    op.drop_constraint(op.f('ck_users_scheduler_turn'),'users',type_='check',schema='stocktracker')
    op.drop_column('users','scheduler_turn',schema='stocktracker')
