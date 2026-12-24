"""The link of a product page that its owner made public. Adds only."""
from alembic import op
import sqlalchemy as sa

revision='20261224_0032'
down_revision='20261224_0031'
branch_labels=depends_on=None


def upgrade():
    op.create_table('tracker_shares',
    sa.Column('watch_id', sa.Uuid(), nullable=False),
    sa.Column('code', sa.String(length=22), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("code ~ '^[A-Za-z0-9]{22}$'", name=op.f('ck_tracker_shares_code')),
    sa.ForeignKeyConstraint(['watch_id'], ['stocktracker.tracker_watches.id'], name=op.f('fk_tracker_shares_watch_id_tracker_watches'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('watch_id', name=op.f('pk_tracker_shares')),
    sa.UniqueConstraint('code', name='uq_tracker_shares_code'),
    schema='stocktracker'
    )


def downgrade():
    op.drop_table('tracker_shares',schema='stocktracker')
