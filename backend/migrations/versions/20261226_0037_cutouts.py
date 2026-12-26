"""Products without their background. Adds one empty table."""
from alembic import op
import sqlalchemy as sa

revision='20261226_0037'
down_revision='20261225_0036'
branch_labels=depends_on=None


def upgrade():
    op.create_table('tracker_cutouts',
    sa.Column('item_id', sa.Uuid(), nullable=False),
    sa.Column('photo', sa.String(length=2048), nullable=False),
    sa.Column('tries', sa.Integer(), nullable=False),
    sa.Column('asked_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('code', sa.String(length=22), nullable=True),
    sa.Column('picture', sa.LargeBinary(), nullable=True),
    sa.Column('refused', sa.String(length=40), nullable=True),
    sa.CheckConstraint('(code IS NULL) = (picture IS NULL)', name=op.f('ck_tracker_cutouts_code')),
    sa.CheckConstraint('picture IS NULL OR refused IS NULL', name=op.f('ck_tracker_cutouts_answer')),
    sa.CheckConstraint('tries > 0', name=op.f('ck_tracker_cutouts_tries')),
    sa.ForeignKeyConstraint(['item_id'], ['stocktracker.tracker_items.id'], name=op.f('fk_tracker_cutouts_item_id_tracker_items'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('item_id', name=op.f('pk_tracker_cutouts')),
    schema='stocktracker'
    )
    op.create_index('ix_tracker_cutouts_code', 'tracker_cutouts', ['code'], unique=False, schema='stocktracker')


def downgrade():
    # The pages show the whole photo again. The pictures can be made once more.
    op.drop_table('tracker_cutouts',schema='stocktracker')
