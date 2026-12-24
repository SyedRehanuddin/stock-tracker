"""Retained per-cycle jobs and immutable claim-generation beneficiary snapshots."""
from datetime import datetime
from uuid import UUID
from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Index, String, UniqueConstraint, Uuid, text
from sqlalchemy.orm import Mapped, mapped_column
from ..database.base import Base, CreatedMixin, IdentityMixin, UTCDateTime
from .schema import JOB_CHECKS, UNRESOLVED


class RealCheckJob(IdentityMixin, CreatedMixin, Base):
    __tablename__ = 'real_check_jobs'
    __table_args__ = (
        UniqueConstraint('stream_id', 'cycle_number', name='uq_real_check_jobs_stream'),
        UniqueConstraint('id', 'stream_id', name='uq_real_check_jobs_observation_reference'),
        UniqueConstraint('request_id', name='uq_real_check_jobs_request'),
        UniqueConstraint('claim_digest', name='uq_real_check_jobs_claim'),
        UniqueConstraint('asa_successor_of',name='uq_real_check_jobs_asa_successor'),
        *(CheckConstraint(sql, name=name) for name, sql in JOB_CHECKS.items()),
        Index('ix_real_check_jobs_state_expiry', 'state', 'lease_expires_at', 'id'),
        Index('uq_real_check_jobs_unresolved', 'stream_id', unique=True, postgresql_where=text('('+UNRESOLVED+') AND asa_successor_of IS NULL')),
        Index('uq_real_check_jobs_asa_unresolved', 'stream_id', unique=True, postgresql_where=text('('+UNRESOLVED+') AND asa_successor_of IS NOT NULL')),
    )
    stream_id: Mapped[UUID] = mapped_column(Uuid(), ForeignKey('stocktracker.observation_streams.id', ondelete='RESTRICT'), nullable=False)
    request_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    cycle_number: Mapped[int] = mapped_column(BigInteger(), nullable=False, default=1, server_default='1')
    kind: Mapped[str] = mapped_column(String(20), nullable=False, default='LIFECYCLE', server_default='LIFECYCLE')
    source_origin: Mapped[str] = mapped_column(String(20), nullable=False, default='OFFLINE_FIXTURE', server_default='OFFLINE_FIXTURE')
    state: Mapped[str] = mapped_column(String(20), nullable=False)
    generation: Mapped[int] = mapped_column(BigInteger(), nullable=False, default=0, server_default='0')
    claim_digest: Mapped[str | None] = mapped_column(String(64), nullable=True)
    claimed_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    dispatch_intent_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    # Historical authorization snapshots, not FKs that block unsubscribe/delete.
    sponsor_id: Mapped[UUID | None] = mapped_column(Uuid(), nullable=True)
    subscription_id: Mapped[UUID | None] = mapped_column(Uuid(), nullable=True)
    subscription_updated_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    settings_updated_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    asa_successor_of: Mapped[UUID | None] = mapped_column(Uuid(),ForeignKey('stocktracker.real_check_jobs.id',ondelete='RESTRICT',name='fk_real_check_jobs_asa_successor'))


class RealCheckBeneficiary(Base):
    """No subscription FK: unsubscribe cannot erase or block claim evidence."""
    __tablename__ = 'real_check_beneficiaries'
    __table_args__ = (
        CheckConstraint('generation > 0', name='generation'),
        CheckConstraint('isfinite(subscription_updated_at) AND (settings_updated_at IS NULL OR isfinite(settings_updated_at))', name='snapshot_time'),
    )
    job_id: Mapped[UUID] = mapped_column(Uuid(), ForeignKey('stocktracker.real_check_jobs.id', ondelete='RESTRICT'), primary_key=True)
    generation: Mapped[int] = mapped_column(BigInteger(), primary_key=True)
    subscription_id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    subscription_updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    settings_updated_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    alert_preference_revision: Mapped[UUID | None] = mapped_column(Uuid(), nullable=True)
