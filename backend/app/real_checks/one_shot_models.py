"""Finite operator binding for an existing provider job, not another work queue."""
from datetime import datetime
from uuid import UUID
from sqlalchemy import CheckConstraint, ForeignKey, Uuid
from sqlalchemy.orm import Mapped, mapped_column
from ..database.base import Base, UTCDateTime

CHECKS = {
    'finite': 'isfinite(approved_at) AND isfinite(expires_at) AND approved_at < expires_at AND expires_at <= approved_at + interval \'10 minutes\'',
    'consent': 'consented_at IS NULL OR (isfinite(consented_at) AND approved_at <= consented_at AND consented_at < expires_at)',
    'snapshots': 'isfinite(subscription_updated_at) AND (settings_updated_at IS NULL OR isfinite(settings_updated_at))',
}


class ClairOneShotAuthorization(Base):
    __tablename__ = 'clair_one_shot_authorizations'
    __table_args__ = tuple(CheckConstraint(sql, name=name) for name, sql in CHECKS.items())
    job_id: Mapped[UUID] = mapped_column(Uuid(), ForeignKey('stocktracker.real_check_jobs.id', ondelete='RESTRICT',name='fk_clair_one_shot_job'), primary_key=True)
    owner_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    subscription_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    window_id: Mapped[UUID] = mapped_column(Uuid(), ForeignKey('stocktracker.provider_quota_windows.id', ondelete='RESTRICT',name='fk_clair_one_shot_window'), nullable=False)
    approval_revision: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    evidence_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    approved_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    subscription_updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    settings_updated_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    consented_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
