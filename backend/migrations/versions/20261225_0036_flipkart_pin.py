"""PIN codes for Flipkart too. Each shop remembers its own refused price. Adds one empty column."""
from alembic import op
import sqlalchemy as sa

revision='20261225_0036'
down_revision='20261225_0035'
branch_labels=depends_on=None


def upgrade():
    op.add_column('tracker_watches', sa.Column('flipkart_rejected_price', sa.Numeric(precision=12, scale=2), nullable=True), schema='stocktracker')


def downgrade():
    op.drop_column('tracker_watches', 'flipkart_rejected_price', schema='stocktracker')
