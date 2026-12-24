"""Shared simulated restock event ledger with linked adjacent observations.

Revision ID: 20261017_0006
Revises: 20261017_0005
"""
from alembic import op,context
import sqlalchemy as sa
revision='20261017_0006'
down_revision='20261017_0005'
branch_labels=None
depends_on=None


def upgrade():
    op.create_unique_constraint('uq_stock_check_attempts_event_reference','stock_check_attempts',['id','product_id','simulated','mock_sequence'],schema='stocktracker')
    op.create_table('stock_events',
        sa.Column('id',sa.Uuid(),nullable=False),
        sa.Column('product_id',sa.Uuid(),nullable=False),
        sa.Column('event_type',sa.Enum('RESTOCK',name=op.f('ck_stock_events_stock_event_type'),native_enum=False,create_constraint=True),server_default='RESTOCK',nullable=False),
        sa.Column('triggering_observation_id',sa.Uuid(),nullable=False),
        sa.Column('previous_observation_id',sa.Uuid(),nullable=False),
        sa.Column('triggering_sequence',sa.BigInteger(),nullable=False),
        sa.Column('previous_sequence',sa.BigInteger(),nullable=False),
        sa.Column('simulated',sa.Boolean(),server_default=sa.true(),nullable=False),
        sa.Column('created_at',sa.DateTime(timezone=True),server_default=sa.func.now(),nullable=False),
        sa.ForeignKeyConstraint(['product_id','simulated'],['stocktracker.products.id','stocktracker.products.simulated'],ondelete='RESTRICT',name='fk_stock_events_product_simulated'),
        sa.ForeignKeyConstraint(['triggering_observation_id','product_id','simulated','triggering_sequence'],['stocktracker.stock_check_attempts.id','stocktracker.stock_check_attempts.product_id','stocktracker.stock_check_attempts.simulated','stocktracker.stock_check_attempts.mock_sequence'],ondelete='RESTRICT',name='fk_stock_events_trigger'),
        sa.ForeignKeyConstraint(['previous_observation_id','product_id','simulated','previous_sequence'],['stocktracker.stock_check_attempts.id','stocktracker.stock_check_attempts.product_id','stocktracker.stock_check_attempts.simulated','stocktracker.stock_check_attempts.mock_sequence'],ondelete='RESTRICT',name='fk_stock_events_previous'),
        sa.PrimaryKeyConstraint('id',name=op.f('pk_stock_events')),
        sa.UniqueConstraint('triggering_observation_id',name='uq_stock_events_trigger'),
        sa.CheckConstraint('simulated',name=op.f('ck_stock_events_simulated')),
        sa.CheckConstraint('previous_sequence > 0 AND triggering_sequence = previous_sequence + 1',name=op.f('ck_stock_events_adjacent')),schema='stocktracker')
    op.create_index('ix_stock_events_product_sequence','stock_events',['product_id',sa.text('triggering_sequence DESC'),sa.text('id DESC')],schema='stocktracker')
    op.execute('REVOKE UPDATE ON stocktracker.stock_events FROM stocktracker_app')


def downgrade():
    if context.is_offline_mode() or op.get_bind().scalar(sa.text('SELECT current_database()'))!='stocktracker_v2_test':
        raise RuntimeError('Downgrade is restricted to the isolated test database.')
    op.drop_table('stock_events',schema='stocktracker')
    op.drop_constraint('uq_stock_check_attempts_event_reference','stock_check_attempts',type_='unique',schema='stocktracker')
