"""Quota ledger with nullable operator-only ASA retained-attempt audit bindings."""
from datetime import datetime
from uuid import UUID, uuid4
from sqlalchemy import Boolean,CheckConstraint,ForeignKey,ForeignKeyConstraint,Index,Integer,String,UniqueConstraint,Uuid
from sqlalchemy.orm import Mapped,mapped_column
from ..base import Base,IdentityMixin,CreatedMixin,UTCDateTime
from .quota_rules import WINDOW_CHECKS,RESERVATION_CHECKS


class ProviderQuotaWindow(IdentityMixin,Base):
    __tablename__='provider_quota_windows'
    __table_args__=(
        UniqueConstraint('provider_id','starts_at',name='uq_provider_quota_windows_provider_start'),
        UniqueConstraint('provider_id','evidence_id',name='uq_provider_quota_windows_evidence'),
        UniqueConstraint('id','provider_id','unit_cost',name='uq_provider_quota_windows_cost_reference'),
        UniqueConstraint('id','provider_id','unit_cost','billing_unit',name='uq_provider_quota_windows_billing_reference'),
        UniqueConstraint('asa_retained_job_id',name='uq_provider_quota_windows_asa_successor'),
        *(CheckConstraint(sql,name=name) for name,sql in WINDOW_CHECKS.items()),
    )
    provider_id: Mapped[str]=mapped_column(String(32),nullable=False)
    starts_at: Mapped[datetime]=mapped_column(UTCDateTime(),nullable=False)
    ends_at: Mapped[datetime]=mapped_column(UTCDateTime(),nullable=False)
    verified_at: Mapped[datetime]=mapped_column(UTCDateTime(),nullable=False)
    verified_until: Mapped[datetime]=mapped_column(UTCDateTime(),nullable=False)
    free_grant: Mapped[int]=mapped_column(Integer(),nullable=False)
    verified_remaining: Mapped[int]=mapped_column(Integer(),nullable=False)
    cap: Mapped[int]=mapped_column(Integer(),nullable=False)
    unit_cost: Mapped[int]=mapped_column(Integer(),nullable=False)
    billing_unit: Mapped[str]=mapped_column(String(16),nullable=False,default='LEGACY_UNITS',server_default='LEGACY_UNITS')
    evidence_mode: Mapped[str]=mapped_column(String(24),nullable=False,default='EXACT_ACCOUNT',server_default='EXACT_ACCOUNT')
    evidence_id: Mapped[UUID]=mapped_column(Uuid(),nullable=False)
    entitlement_verified: Mapped[bool]=mapped_column(Boolean(),nullable=False)
    boundary_verified: Mapped[bool]=mapped_column(Boolean(),nullable=False)
    paid_spend_blocked: Mapped[bool]=mapped_column(Boolean(),nullable=False)
    asa_retained_job_id: Mapped[UUID | None]=mapped_column(Uuid(),ForeignKey('stocktracker.real_check_jobs.id',ondelete='RESTRICT',name='fk_quota_asa_retained_job',use_alter=True))
    asa_retained_debit_id: Mapped[UUID | None]=mapped_column(Uuid(),ForeignKey('stocktracker.provider_quota_reservations.id',ondelete='RESTRICT',name='fk_quota_asa_retained_debit',use_alter=True))
    asa_stopped_revision: Mapped[UUID | None]=mapped_column(Uuid())


class ProviderQuotaReservation(IdentityMixin,CreatedMixin,Base):
    __tablename__='provider_quota_reservations'
    __table_args__=(
        UniqueConstraint('provider_id','request_id',name='uq_provider_quota_reservations_request'),
        ForeignKeyConstraint(['window_id','provider_id','units'],
            ['stocktracker.provider_quota_windows.id','stocktracker.provider_quota_windows.provider_id','stocktracker.provider_quota_windows.unit_cost'],
            ondelete='RESTRICT',name='fk_provider_quota_reservations_window_cost'),
        ForeignKeyConstraint(['window_id','provider_id','units','billing_unit'],
            ['stocktracker.provider_quota_windows.id','stocktracker.provider_quota_windows.provider_id',
             'stocktracker.provider_quota_windows.unit_cost','stocktracker.provider_quota_windows.billing_unit'],
            ondelete='RESTRICT',name='fk_provider_quota_reservations_billing'),
        *(CheckConstraint(sql,name=name) for name,sql in RESERVATION_CHECKS.items()),
        Index('ix_provider_quota_reservations_window_state','window_id','state'),
        Index('ix_provider_quota_dispatch','provider_id','dispatched_at'),
    )
    window_id: Mapped[UUID]=mapped_column(Uuid(),nullable=False)
    request_id: Mapped[UUID]=mapped_column(Uuid(),nullable=False)
    provider_id: Mapped[str]=mapped_column(String(32),nullable=False)
    units: Mapped[int]=mapped_column(Integer(),nullable=False)
    billing_unit: Mapped[str]=mapped_column(String(16),nullable=False,default='LEGACY_UNITS',server_default='LEGACY_UNITS')
    state: Mapped[str]=mapped_column(String(16),nullable=False)
    dispatched_at: Mapped[datetime | None]=mapped_column(UTCDateTime(),nullable=True)
    settled_at: Mapped[datetime | None]=mapped_column(UTCDateTime(),nullable=True)


CONTROL_CHECKS = {
    'provider': "provider_id IN ('clair','amazon-scraper-api')",
    'time': '(approved_at IS NULL OR isfinite(approved_at)) AND (expires_at IS NULL OR isfinite(expires_at))',
    'approval': 'NOT enabled OR (window_id IS NOT NULL AND evidence_id IS NOT NULL AND approved_at IS NOT NULL AND expires_at IS NOT NULL AND approved_at < expires_at AND source_use_verified AND exclusive_account_verified)',
}


class ProviderExecutionControl(Base):
    __tablename__ = 'provider_execution_controls'
    __table_args__ = tuple(CheckConstraint(sql, name=name) for name, sql in CONTROL_CHECKS.items())
    provider_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    window_id: Mapped[UUID | None] = mapped_column(Uuid(), ForeignKey('stocktracker.provider_quota_windows.id', ondelete='RESTRICT'))
    revision: Mapped[UUID] = mapped_column(Uuid(), nullable=False, default=uuid4)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default='false')
    approved_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    evidence_id: Mapped[UUID | None] = mapped_column(Uuid())
    source_use_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default='false')
    exclusive_account_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default='false')
