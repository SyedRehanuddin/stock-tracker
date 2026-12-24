"""Pausing one product's messages, and which Telegram messages were already handled. Adds only."""
from alembic import op
import sqlalchemy as sa

revision='20261224_0029'
down_revision='20261224_0028'
branch_labels=depends_on=None


def upgrade():
    op.add_column('tracker_watches', sa.Column('paused', sa.Boolean(), server_default=sa.text('false'), nullable=False),
                  schema='stocktracker')
    op.create_table('tracker_bot_updates',
    sa.Column('id', sa.BigInteger(), autoincrement=False, nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_tracker_bot_updates')),
    schema='stocktracker'
    )


def downgrade():
    op.drop_table('tracker_bot_updates',schema='stocktracker')
    op.drop_column('tracker_watches','paused',schema='stocktracker')
