"""Tables for real price checks for every user. Adds only; existing tables are untouched."""
from alembic import op
import sqlalchemy as sa

revision='20261223_0027'
down_revision='20261101_0026'
branch_labels=depends_on=None


def upgrade():
    op.create_table('tracker_items',
    sa.Column('asin', sa.String(length=10), nullable=False),
    sa.Column('name', sa.String(length=512), nullable=True),
    sa.Column('image_url', sa.String(length=2048), nullable=True),
    sa.Column('price', sa.Numeric(precision=12, scale=2), nullable=True),
    sa.Column('list_price', sa.Numeric(precision=12, scale=2), nullable=True),
    sa.Column('available', sa.Boolean(), nullable=True),
    sa.Column('rating', sa.Numeric(precision=2, scale=1), nullable=True),
    sa.Column('ratings_count', sa.BigInteger(), nullable=True),
    sa.Column('checked_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('next_check_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('failures', sa.Integer(), nullable=False),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("asin ~ '^[A-Z0-9]{10}$'", name=op.f('ck_tracker_items_asin')),
    sa.CheckConstraint('failures >= 0', name=op.f('ck_tracker_items_failures')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_tracker_items')),
    sa.UniqueConstraint('asin', name='uq_tracker_items_asin'),
    schema='stocktracker'
    )
    op.create_index('ix_tracker_items_next_check_at', 'tracker_items', ['next_check_at'], unique=False, schema='stocktracker')
    op.create_table('tracker_prices',
    sa.Column('item_id', sa.Uuid(), nullable=False),
    sa.Column('checked_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('price', sa.Numeric(precision=12, scale=2), nullable=True),
    sa.Column('available', sa.Boolean(), nullable=False),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.ForeignKeyConstraint(['item_id'], ['stocktracker.tracker_items.id'], name=op.f('fk_tracker_prices_item_id_tracker_items'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_tracker_prices')),
    schema='stocktracker'
    )
    op.create_index('ix_tracker_prices_item_id', 'tracker_prices', ['item_id', 'checked_at'], unique=False, schema='stocktracker')
    op.create_table('tracker_watches',
    sa.Column('user_id', sa.Uuid(), nullable=False),
    sa.Column('item_id', sa.Uuid(), nullable=False),
    sa.Column('pin', sa.String(length=6), nullable=True),
    sa.Column('target_price', sa.Numeric(precision=12, scale=2), nullable=True),
    sa.Column('alerted_price', sa.Numeric(precision=12, scale=2), nullable=True),
    sa.Column('pin_rejected_price', sa.Numeric(precision=12, scale=2), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("pin IS NULL OR pin ~ '^[1-9][0-9]{5}$'", name=op.f('ck_tracker_watches_pin')),
    sa.CheckConstraint('target_price IS NULL OR target_price > 0', name=op.f('ck_tracker_watches_target_price')),
    sa.ForeignKeyConstraint(['item_id'], ['stocktracker.tracker_items.id'], name=op.f('fk_tracker_watches_item_id_tracker_items'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['stocktracker.users.id'], name=op.f('fk_tracker_watches_user_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_tracker_watches')),
    sa.UniqueConstraint('user_id', 'item_id', name='uq_tracker_watches_user_item'),
    schema='stocktracker'
    )
    op.create_index('ix_tracker_watches_item_id', 'tracker_watches', ['item_id'], unique=False, schema='stocktracker')
    op.create_table('tracker_alerts',
    sa.Column('user_id', sa.Uuid(), nullable=False),
    sa.Column('message', sa.Text(), nullable=False),
    sa.Column('attempts', sa.Integer(), nullable=False),
    sa.Column('sent_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('attempts >= 0', name=op.f('ck_tracker_alerts_attempts')),
    sa.ForeignKeyConstraint(['user_id'], ['stocktracker.users.id'], name=op.f('fk_tracker_alerts_user_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_tracker_alerts')),
    schema='stocktracker'
    )
    op.create_index('ix_tracker_alerts_unsent', 'tracker_alerts', ['sent_at', 'created_at'], unique=False, schema='stocktracker')
    op.create_table('tracker_telegram',
    sa.Column('user_id', sa.Uuid(), nullable=False),
    sa.Column('chat_id', sa.BigInteger(), nullable=True),
    sa.Column('code_digest', sa.String(length=64), nullable=True),
    sa.Column('code_expires_at', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['user_id'], ['stocktracker.users.id'], name=op.f('fk_tracker_telegram_user_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('user_id', name=op.f('pk_tracker_telegram')),
    sa.UniqueConstraint('code_digest', name='uq_tracker_telegram_code_digest'),
    schema='stocktracker'
    )
    op.create_table('tracker_usage',
    sa.Column('name', sa.String(length=100), nullable=False),
    sa.Column('used', sa.Integer(), nullable=False),
    sa.CheckConstraint('used >= 0', name=op.f('ck_tracker_usage_used')),
    sa.PrimaryKeyConstraint('name', name=op.f('pk_tracker_usage')),
    schema='stocktracker'
    )


def downgrade():
    for name in ('tracker_usage','tracker_telegram','tracker_alerts','tracker_watches','tracker_prices','tracker_items'):
        op.drop_table(name,schema='stocktracker')
