"""What else each check saw. Adds two tables only, so the running site and its saved prices are untouched."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision='20261224_0028'
down_revision='20261223_0027'
branch_labels=depends_on=None


def upgrade():
    op.create_table('tracker_details',
    sa.Column('item_id', sa.Uuid(), nullable=False),
    sa.Column('data', postgresql.JSONB(), nullable=False),
    sa.Column('checked_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['item_id'], ['stocktracker.tracker_items.id'], name=op.f('fk_tracker_details_item_id_tracker_items'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('item_id', name=op.f('pk_tracker_details')),
    schema='stocktracker'
    )
    op.create_table('tracker_facts',
    sa.Column('item_id', sa.Uuid(), nullable=False),
    sa.Column('checked_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('rank', sa.Integer(), nullable=True),
    sa.Column('rank_in', sa.String(length=200), nullable=True),
    sa.Column('seller', sa.String(length=200), nullable=True),
    sa.Column('sellers', sa.Integer(), nullable=True),
    sa.Column('bought', sa.Integer(), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.ForeignKeyConstraint(['item_id'], ['stocktracker.tracker_items.id'], name=op.f('fk_tracker_facts_item_id_tracker_items'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_tracker_facts')),
    schema='stocktracker'
    )
    op.create_index('ix_tracker_facts_item_id', 'tracker_facts', ['item_id', 'checked_at'], unique=False, schema='stocktracker')


def downgrade():
    for name in ('tracker_facts','tracker_details'):
        op.drop_table(name,schema='stocktracker')
