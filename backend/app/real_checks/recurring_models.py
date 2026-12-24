"""Finite, provenance-separated operator plans linked to the existing job queue."""
from datetime import datetime
from uuid import UUID,uuid4
from sqlalchemy import CheckConstraint,ForeignKey,Index,Integer,String,UniqueConstraint,Uuid
from sqlalchemy.orm import Mapped,mapped_column
from ..database.base import Base,UTCDateTime


class MonitoringGrant(Base):
    __tablename__='monitoring_grants'
    __table_args__=(
        CheckConstraint("provider_id = 'clair' AND source_origin IN ('OFFLINE_FIXTURE','NATIVE_HTTPS')",name='offline_only'),
        CheckConstraint("isfinite(approved_at) AND isfinite(expires_at) AND approved_at < expires_at AND expires_at <= approved_at + interval '10 minutes'",name='finite'),
        CheckConstraint('max_checks BETWEEN 1 AND 3 AND interval_seconds BETWEEN 90 AND 300 AND unit_cost BETWEEN 1 AND 11500',name='limits'),
        CheckConstraint('consented_at IS NULL OR (isfinite(consented_at) AND approved_at <= consented_at AND consented_at < expires_at)',name='consent'),
        CheckConstraint('revoked_at IS NULL OR (isfinite(revoked_at) AND revoked_at >= approved_at)',name='revocation'),
        CheckConstraint('isfinite(subscription_updated_at) AND (settings_updated_at IS NULL OR isfinite(settings_updated_at))',name='snapshots'),
        UniqueConstraint('window_id','owner_id','subscription_id','stream_id',name='uq_monitoring_grants_plan'),
        Index('ix_monitoring_grants_owner','owner_id','subscription_id','approved_at','id'),
    )
    id:Mapped[UUID]=mapped_column(Uuid(),primary_key=True,default=uuid4)
    owner_id:Mapped[UUID]=mapped_column(Uuid(),nullable=False)
    subscription_id:Mapped[UUID]=mapped_column(Uuid(),nullable=False)
    stream_id:Mapped[UUID]=mapped_column(Uuid(),ForeignKey('stocktracker.observation_streams.id',ondelete='RESTRICT'),nullable=False)
    window_id:Mapped[UUID]=mapped_column(Uuid(),ForeignKey('stocktracker.provider_quota_windows.id',ondelete='RESTRICT'),nullable=False)
    approval_revision:Mapped[UUID]=mapped_column(Uuid(),nullable=False)
    evidence_id:Mapped[UUID]=mapped_column(Uuid(),nullable=False)
    provider_id:Mapped[str]=mapped_column(String(32),nullable=False,default='clair',server_default='clair')
    source_origin:Mapped[str]=mapped_column(String(32),nullable=False,default='OFFLINE_FIXTURE',server_default='OFFLINE_FIXTURE')
    approved_at:Mapped[datetime]=mapped_column(UTCDateTime(),nullable=False)
    expires_at:Mapped[datetime]=mapped_column(UTCDateTime(),nullable=False)
    max_checks:Mapped[int]=mapped_column(Integer(),nullable=False)
    interval_seconds:Mapped[int]=mapped_column(Integer(),nullable=False)
    unit_cost:Mapped[int]=mapped_column(Integer(),nullable=False)
    subscription_updated_at:Mapped[datetime]=mapped_column(UTCDateTime(),nullable=False)
    settings_updated_at:Mapped[datetime|None]=mapped_column(UTCDateTime())
    consented_at:Mapped[datetime|None]=mapped_column(UTCDateTime())
    revoked_at:Mapped[datetime|None]=mapped_column(UTCDateTime())


class MonitoringGrantJob(Base):
    __tablename__='monitoring_grant_jobs'
    __table_args__=(UniqueConstraint('grant_id','ordinal',name='uq_monitoring_grant_jobs_slot'),
        CheckConstraint('ordinal BETWEEN 1 AND 3',name='slot'))
    job_id:Mapped[UUID]=mapped_column(Uuid(),ForeignKey('stocktracker.real_check_jobs.id',ondelete='RESTRICT'),primary_key=True)
    grant_id:Mapped[UUID]=mapped_column(Uuid(),ForeignKey('stocktracker.monitoring_grants.id',ondelete='RESTRICT'),nullable=False)
    ordinal:Mapped[int]=mapped_column(Integer(),nullable=False)
