"""A second shop for a followed product. Adds one empty column."""
from alembic import op
import sqlalchemy as sa

revision='20261225_0035'
down_revision='20261224_0034'
branch_labels=depends_on=None


def upgrade():
    op.add_column('tracker_watches', sa.Column('other_id', sa.Uuid(), nullable=True), schema='stocktracker')
    op.create_foreign_key(op.f('fk_tracker_watches_other_id_tracker_items'), 'tracker_watches', 'tracker_items', ['other_id'], ['id'],
                          source_schema='stocktracker', referent_schema='stocktracker', ondelete='SET NULL')
    op.create_check_constraint(op.f('ck_tracker_watches_other_id'), 'tracker_watches', 'other_id <> item_id', schema='stocktracker')
    op.create_index('ix_tracker_watches_other_id', 'tracker_watches', ['other_id'], schema='stocktracker')


def downgrade():
    # The first shop of every product stays, with its target.
    op.drop_index('ix_tracker_watches_other_id', 'tracker_watches', schema='stocktracker')
    op.drop_constraint(op.f('ck_tracker_watches_other_id'), 'tracker_watches', schema='stocktracker', type_='check')
    op.drop_constraint(op.f('fk_tracker_watches_other_id_tracker_items'), 'tracker_watches', schema='stocktracker', type_='foreignkey')
    op.drop_column('tracker_watches', 'other_id', schema='stocktracker')
