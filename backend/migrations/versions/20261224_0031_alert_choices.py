"""What each person wants to hear about besides their target and restocks, and their quiet hours. Adds only."""
from alembic import op
import sqlalchemy as sa

revision='20261224_0031'
down_revision='20261224_0030'
branch_labels=depends_on=None


def upgrade():
    op.create_table('tracker_choices',
    sa.Column('user_id', sa.Uuid(), nullable=False),
    sa.Column('lowest', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('big_drop', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('new_seller', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('weekly_since', sa.DateTime(timezone=True), nullable=True),
    sa.Column('quiet_from', sa.Integer(), nullable=True),
    sa.Column('quiet_until', sa.Integer(), nullable=True),
    sa.CheckConstraint('num_nonnulls(quiet_from, quiet_until) IN (0, 2) AND quiet_from BETWEEN 0 AND 23 '
                       'AND quiet_until BETWEEN 0 AND 23 AND quiet_from <> quiet_until', name=op.f('ck_tracker_choices_quiet')),
    sa.ForeignKeyConstraint(['user_id'], ['stocktracker.users.id'], name=op.f('fk_tracker_choices_user_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('user_id', name=op.f('pk_tracker_choices')),
    schema='stocktracker'
    )


def downgrade():
    op.drop_table('tracker_choices',schema='stocktracker')
