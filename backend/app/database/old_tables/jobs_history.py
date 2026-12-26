"""Frozen R4A job shape for revision 0013; independent of evolving ORM rules."""
from sqlalchemy import Table, Column, Uuid, String, BigInteger, DateTime, ForeignKey, UniqueConstraint, CheckConstraint, Index, func

CHECKS = {'state': "state IN ('READY','LEASED','INTENT','VALIDATED_OFFLINE','CANCELED','RECONCILE')", 'generation': 'generation >= 0', 'finite': 'isfinite(created_at) AND (claimed_at IS NULL OR isfinite(claimed_at)) AND (lease_expires_at IS NULL OR isfinite(lease_expires_at)) AND (dispatch_intent_at IS NULL OR isfinite(dispatch_intent_at)) AND (finished_at IS NULL OR (isfinite(finished_at) AND finished_at >= created_at))', 'lease': "(claim_digest IS NULL AND claimed_at IS NULL AND lease_expires_at IS NULL) OR (claim_digest IS NOT NULL AND claim_digest ~ '^[0-9a-f]{64}$' AND claimed_at IS NOT NULL AND lease_expires_at IS NOT NULL AND generation > 0 AND lease_expires_at >= claimed_at + interval '5 seconds' AND lease_expires_at <= claimed_at + interval '300 seconds')", 'sponsor': '(sponsor_id IS NULL AND subscription_id IS NULL AND subscription_updated_at IS NULL AND settings_updated_at IS NULL) OR (sponsor_id IS NOT NULL AND subscription_id IS NOT NULL AND subscription_updated_at IS NOT NULL AND isfinite(subscription_updated_at) AND (settings_updated_at IS NULL OR isfinite(settings_updated_at)))', 'lifecycle': "(state = 'READY' AND claim_digest IS NULL AND dispatch_intent_at IS NULL AND finished_at IS NULL AND sponsor_id IS NULL) OR (state IN ('LEASED','INTENT') AND claim_digest IS NOT NULL AND sponsor_id IS NOT NULL AND finished_at IS NULL AND ((state = 'LEASED' AND dispatch_intent_at IS NULL) OR (state = 'INTENT' AND dispatch_intent_at IS NOT NULL AND dispatch_intent_at >= claimed_at AND dispatch_intent_at < lease_expires_at))) OR (state IN ('VALIDATED_OFFLINE','CANCELED','RECONCILE') AND claim_digest IS NULL AND finished_at IS NOT NULL AND (dispatch_intent_at IS NULL OR finished_at >= dispatch_intent_at) AND (state <> 'VALIDATED_OFFLINE' OR (sponsor_id IS NOT NULL AND generation > 0)))"}


def jobs_before_cycles(metadata):
    return Table('real_check_jobs', metadata,
        Column('id', Uuid(), primary_key=True),
        Column('created_at', DateTime(timezone=True), nullable=False, server_default=func.now()),
        Column('stream_id', Uuid(), ForeignKey('stocktracker.observation_streams.id', ondelete='RESTRICT'), nullable=False),
        Column('request_id', Uuid(), nullable=False),
        Column('state', String(20), nullable=False),
        Column('generation', BigInteger(), nullable=False, server_default='0'),
        Column('claim_digest', String(64), nullable=True),
        *(Column(name, DateTime(timezone=True), nullable=True) for name in ('claimed_at','lease_expires_at','dispatch_intent_at','finished_at','subscription_updated_at','settings_updated_at')),
        Column('sponsor_id', Uuid(), nullable=True),
        Column('subscription_id', Uuid(), nullable=True),
        UniqueConstraint('stream_id', name='uq_real_check_jobs_stream'),
        UniqueConstraint('request_id', name='uq_real_check_jobs_request'),
        UniqueConstraint('claim_digest', name='uq_real_check_jobs_claim'),
        *(CheckConstraint(sql, name=name) for name, sql in CHECKS.items()),
        Index('ix_real_check_jobs_state_expiry', 'state', 'lease_expires_at', 'id'),
        schema='stocktracker')
