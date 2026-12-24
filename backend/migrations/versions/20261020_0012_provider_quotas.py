"""Offline, fail-closed free quota windows and durable request reservations.

Revision ID: 20261020_0012
Revises: 20261020_0011
No entitlement seeds, business rewrites, observation changes or provider calls.
"""
from alembic import op
import sqlalchemy as sa

revision='20261020_0012'
down_revision='20261020_0011'
branch_labels=None
depends_on=None

# Frozen, independent SQL, never imported from evolving application models.
WINDOW_CHECKS={
    'provider_cost': "(provider_id = 'amazon-scraper-api' AND unit_cost = 5 AND free_grant <= 5000) OR (provider_id = 'clair' AND unit_cost = 1 AND free_grant <= 200)",
    'verification': 'entitlement_verified AND boundary_verified AND paid_spend_blocked',
    'limits': 'unit_cost <= cap AND cap < free_grant AND cap <= verified_remaining AND verified_remaining > 0 AND verified_remaining <= free_grant',
    'window': 'isfinite(starts_at) AND isfinite(ends_at) AND starts_at < ends_at',
    'evidence_time': 'isfinite(verified_at) AND isfinite(verified_until) AND starts_at <= verified_at AND verified_at < verified_until AND verified_until <= ends_at',
}
RESERVATION_CHECKS={
    'state': "state IN ('RESERVED','UNCERTAIN','CHARGED','RELEASED')",
    'units': 'units > 0',
    'timestamps': 'isfinite(created_at) AND (dispatched_at IS NULL OR (isfinite(dispatched_at) AND dispatched_at >= created_at)) AND (settled_at IS NULL OR (isfinite(settled_at) AND settled_at >= created_at)) AND (dispatched_at IS NULL OR (settled_at IS NOT NULL AND settled_at >= dispatched_at))',
    'lifecycle': "(state = 'RESERVED' AND dispatched_at IS NULL AND settled_at IS NULL) OR (state = 'UNCERTAIN' AND settled_at IS NOT NULL) OR (state = 'CHARGED' AND dispatched_at IS NOT NULL AND settled_at IS NOT NULL) OR (state = 'RELEASED' AND dispatched_at IS NULL AND settled_at IS NOT NULL)",
}


def upgrade():
    op.create_table('provider_quota_windows',
        sa.Column('id',sa.Uuid(),nullable=False),
        sa.Column('provider_id',sa.String(32),nullable=False),
        *(sa.Column(name,sa.DateTime(timezone=True),nullable=False) for name in ('starts_at','ends_at','verified_at','verified_until')),
        *(sa.Column(name,sa.Integer(),nullable=False) for name in ('free_grant','verified_remaining','cap','unit_cost')),
        sa.Column('evidence_id',sa.Uuid(),nullable=False),
        *(sa.Column(name,sa.Boolean(),nullable=False) for name in ('entitlement_verified','boundary_verified','paid_spend_blocked')),
        sa.PrimaryKeyConstraint('id',name='pk_provider_quota_windows'),
        sa.UniqueConstraint('provider_id','starts_at',name='uq_provider_quota_windows_provider_start'),
        sa.UniqueConstraint('provider_id','evidence_id',name='uq_provider_quota_windows_evidence'),
        sa.UniqueConstraint('id','provider_id','unit_cost',name='uq_provider_quota_windows_cost_reference'),
        *(sa.CheckConstraint(sql,name=op.f('ck_provider_quota_windows_'+name)) for name,sql in WINDOW_CHECKS.items()),
        schema='stocktracker')
    op.create_table('provider_quota_reservations',
        sa.Column('id',sa.Uuid(),nullable=False),
        sa.Column('created_at',sa.DateTime(timezone=True),server_default=sa.func.now(),nullable=False),
        sa.Column('window_id',sa.Uuid(),nullable=False),
        sa.Column('request_id',sa.Uuid(),nullable=False),
        sa.Column('provider_id',sa.String(32),nullable=False),
        sa.Column('units',sa.Integer(),nullable=False),
        sa.Column('state',sa.String(16),nullable=False),
        sa.Column('dispatched_at',sa.DateTime(timezone=True),nullable=True),
        sa.Column('settled_at',sa.DateTime(timezone=True),nullable=True),
        sa.PrimaryKeyConstraint('id',name='pk_provider_quota_reservations'),
        sa.UniqueConstraint('provider_id','request_id',name='uq_provider_quota_reservations_request'),
        sa.ForeignKeyConstraint(['window_id','provider_id','units'],['stocktracker.provider_quota_windows.id','stocktracker.provider_quota_windows.provider_id','stocktracker.provider_quota_windows.unit_cost'],name='fk_provider_quota_reservations_window_cost',ondelete='RESTRICT'),
        *(sa.CheckConstraint(sql,name=op.f('ck_provider_quota_reservations_'+name)) for name,sql in RESERVATION_CHECKS.items()),
        schema='stocktracker')
    op.create_index('ix_provider_quota_reservations_window_state','provider_quota_reservations',['window_id','state'],schema='stocktracker')
    op.execute('REVOKE INSERT,UPDATE,DELETE ON stocktracker.provider_quota_windows FROM stocktracker_app')
    op.execute('REVOKE UPDATE,DELETE ON stocktracker.provider_quota_reservations FROM stocktracker_app')
    op.execute('GRANT UPDATE (state,dispatched_at,settled_at) ON stocktracker.provider_quota_reservations TO stocktracker_app')


def downgrade():
    raise RuntimeError('Quota history requires retention review; no automatic destructive downgrade.')
