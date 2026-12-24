"""Separate password credentials, opaque sessions and persistent auth counters.

Revision ID: 20261017_0002
Revises: 20261017_0001
"""
from alembic import op, context
import sqlalchemy as sa

revision = '20261017_0002'
down_revision = '20261017_0001'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('password_credentials',
        sa.Column('user_id', sa.Uuid(), nullable=False),
        sa.Column('password_hash', sa.String(512), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint("password_hash LIKE '$argon2id$%' AND length(password_hash) > 40", name=op.f('ck_password_credentials_argon2id')),
        sa.ForeignKeyConstraint(['user_id'], ['stocktracker.users.id'], ondelete='RESTRICT', name=op.f('fk_password_credentials_user_id_users')),
        sa.PrimaryKeyConstraint('user_id', name=op.f('pk_password_credentials')),
        schema='stocktracker')
    op.create_table('auth_sessions',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('user_id', sa.Uuid(), nullable=False),
        sa.Column('token_digest', sa.String(64), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("token_digest ~ '^[0-9a-f]{64}$'", name=op.f('ck_auth_sessions_digest')),
        sa.CheckConstraint('expires_at > created_at', name=op.f('ck_auth_sessions_expiry')),
        sa.CheckConstraint('revoked_at IS NULL OR revoked_at >= created_at', name=op.f('ck_auth_sessions_revocation')),
        sa.ForeignKeyConstraint(['user_id'], ['stocktracker.users.id'], ondelete='RESTRICT', name=op.f('fk_auth_sessions_user_id_users')),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_auth_sessions')),
        sa.UniqueConstraint('token_digest', name=op.f('uq_auth_sessions_token_digest')),
        schema='stocktracker')
    op.create_index('ix_auth_sessions_user_id','auth_sessions',['user_id'],schema='stocktracker')
    op.create_index('ix_auth_sessions_expires_at','auth_sessions',['expires_at'],schema='stocktracker')
    op.create_table('auth_rate_limits',
        sa.Column('key_digest', sa.String(64), nullable=False),
        sa.Column('window_started_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('attempts', sa.Integer(), nullable=False),
        sa.CheckConstraint("key_digest ~ '^[0-9a-f]{64}$'", name=op.f('ck_auth_rate_limits_digest')),
        sa.CheckConstraint('attempts > 0', name=op.f('ck_auth_rate_limits_attempts')),
        sa.PrimaryKeyConstraint('key_digest', name=op.f('pk_auth_rate_limits')),
        schema='stocktracker')
    op.create_index('ix_auth_rate_limits_window_started_at','auth_rate_limits',['window_started_at'],schema='stocktracker')
    for table in ('password_credentials','auth_sessions','auth_rate_limits'):
        op.execute('GRANT SELECT, INSERT, UPDATE, DELETE ON stocktracker.'+table+' TO stocktracker_app')


def downgrade():
    if context.is_offline_mode() or op.get_bind().scalar(sa.text('SELECT current_database()')) != 'stocktracker_v2_test':
        raise RuntimeError('Downgrade is restricted to the isolated test database.')
    for table in ('auth_rate_limits','auth_sessions','password_credentials'):
        op.drop_table(table,schema='stocktracker')
