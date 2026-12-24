"""Bought products, and room for the longer codes of Flipkart products. Adds only."""
from alembic import op
import sqlalchemy as sa

revision='20261224_0033'
down_revision='20261224_0032'
branch_labels=depends_on=None


def upgrade():
    op.create_table('tracker_purchases',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('user_id', sa.Uuid(), nullable=False),
    sa.Column('item_id', sa.Uuid(), nullable=False),
    sa.Column('paid', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('usual', sa.Numeric(precision=12, scale=2), nullable=True),
    sa.Column('lowest', sa.Numeric(precision=12, scale=2), nullable=True),
    sa.Column('highest', sa.Numeric(precision=12, scale=2), nullable=True),
    sa.Column('days', sa.Integer(), nullable=False),
    sa.Column('follow_until', sa.DateTime(timezone=True), nullable=True),
    sa.Column('told_price', sa.Numeric(precision=12, scale=2), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('paid > 0', name=op.f('ck_tracker_purchases_paid')),
    sa.ForeignKeyConstraint(['user_id'], ['stocktracker.users.id'], name=op.f('fk_tracker_purchases_user_id_users'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['item_id'], ['stocktracker.tracker_items.id'], name=op.f('fk_tracker_purchases_item_id_tracker_items'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_tracker_purchases')),
    schema='stocktracker'
    )
    op.create_index('ix_tracker_purchases_user_id', 'tracker_purchases', ['user_id'], schema='stocktracker')
    op.create_index('ix_tracker_purchases_item_id', 'tracker_purchases', ['item_id'], schema='stocktracker')
    op.drop_constraint(op.f('ck_tracker_items_asin'), 'tracker_items', schema='stocktracker', type_='check')
    op.alter_column('tracker_items', 'asin', type_=sa.String(length=16), existing_type=sa.String(length=10),
                    existing_nullable=False, schema='stocktracker')
    op.create_check_constraint(op.f('ck_tracker_items_asin'), 'tracker_items', "asin ~ '^([A-Z0-9]{10}|itm[a-z0-9]{13})$'", schema='stocktracker')


def downgrade():
    # Stops here while a Flipkart product is saved, instead of deleting its history.
    op.drop_constraint(op.f('ck_tracker_items_asin'), 'tracker_items', schema='stocktracker', type_='check')
    op.create_check_constraint(op.f('ck_tracker_items_asin'), 'tracker_items', "asin ~ '^[A-Z0-9]{10}$'", schema='stocktracker')
    op.alter_column('tracker_items', 'asin', type_=sa.String(length=10), existing_type=sa.String(length=16),
                    existing_nullable=False, schema='stocktracker')
    op.drop_table('tracker_purchases',schema='stocktracker')
