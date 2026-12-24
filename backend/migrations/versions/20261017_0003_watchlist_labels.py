"""Personal watchlist labels belong to subscriptions, never shared products.

Revision ID: 20261017_0003
Revises: 20261017_0002
"""
from alembic import op,context
import sqlalchemy as sa

revision='20261017_0003'
down_revision='20261017_0002'
branch_labels=None
depends_on=None


def upgrade():
    op.add_column('user_subscriptions',sa.Column('label',sa.String(120),nullable=True),schema='stocktracker')
    op.create_check_constraint(op.f('ck_user_subscriptions_label'),'user_subscriptions',
        "label IS NULL OR (length(label) BETWEEN 1 AND 120 AND label = btrim(label) AND label !~ '[[:cntrl:]]')",
        schema='stocktracker')


def downgrade():
    if context.is_offline_mode() or op.get_bind().scalar(sa.text('SELECT current_database()'))!='stocktracker_v2_test':
        raise RuntimeError('Downgrade is restricted to the isolated test database.')
    op.drop_constraint('ck_user_subscriptions_label','user_subscriptions',type_='check',schema='stocktracker')
    op.drop_column('user_subscriptions','label',schema='stocktracker')
