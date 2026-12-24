"""Room for the colour or size in the code of a Flipkart product. Changes no row."""
from alembic import op
import sqlalchemy as sa

revision='20261224_0034'
down_revision='20261224_0033'
branch_labels=depends_on=None


def shape(pattern, length, before):
    op.drop_constraint(op.f('ck_tracker_items_asin'), 'tracker_items', schema='stocktracker', type_='check')
    op.alter_column('tracker_items', 'asin', type_=sa.String(length=length), existing_type=sa.String(length=before),
                    existing_nullable=False, schema='stocktracker')
    op.create_check_constraint(op.f('ck_tracker_items_asin'), 'tracker_items', f"asin ~ '{pattern}'", schema='stocktracker')


def upgrade():
    shape('^([A-Z0-9]{10}|itm[a-z0-9]{13}(-[A-Z0-9]{16})?)$', 33, 16)


def downgrade():
    # Stops here while such a product is saved, instead of losing which one it was.
    shape('^([A-Z0-9]{10}|itm[a-z0-9]{13})$', 16, 33)
