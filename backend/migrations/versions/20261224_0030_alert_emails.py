"""Price alerts by email: who confirmed an address and wants them, and which alerts were emailed. Adds only."""
from alembic import op
import sqlalchemy as sa

revision='20261224_0030'
down_revision='20261224_0029'
branch_labels=depends_on=None


def upgrade():
    op.create_table('tracker_emails',
    sa.Column('user_id', sa.Uuid(), nullable=False),
    sa.Column('confirmed_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('since', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['user_id'], ['stocktracker.users.id'], name=op.f('fk_tracker_emails_user_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('user_id', name=op.f('pk_tracker_emails')),
    schema='stocktracker'
    )
    op.add_column('tracker_alerts', sa.Column('mail_attempts', sa.Integer(), server_default=sa.text('0'), nullable=False),
                  schema='stocktracker')
    op.add_column('tracker_alerts', sa.Column('mailed_at', sa.DateTime(timezone=True), nullable=True), schema='stocktracker')


def downgrade():
    op.drop_column('tracker_alerts','mailed_at',schema='stocktracker')
    op.drop_column('tracker_alerts','mail_attempts',schema='stocktracker')
    op.drop_table('tracker_emails',schema='stocktracker')
