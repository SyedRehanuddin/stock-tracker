"""Operator-owned finite execution approval; missing/expired/stopped means deny.

No configuration, credentials, renewal, network or provisioning runs at import.
Only the restricted migration role may change approvals; application reads only.
"""
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, String, Uuid, select, text
from sqlalchemy.orm import Mapped, mapped_column

from ..database.base import Base, UTCDateTime
from ..database.session import build_engine
from .service import LOCK_NAMESPACE, PROVIDER_LOCKS, QuotaDenied, _active, _locked, _target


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


@dataclass(frozen=True)
class ExecutionApproval:
    window_id: UUID
    evidence_id: UUID
    expires_at: datetime
    source_use_verified: bool
    exclusive_account_verified: bool

    def __post_init__(self):
        if (not isinstance(self.window_id, UUID) or not isinstance(self.evidence_id, UUID)
                or not isinstance(self.expires_at, datetime) or self.expires_at.utcoffset() is None
                or self.source_use_verified is not True or self.exclusive_account_verified is not True):
            raise ValueError('Verified finite source/account approval required')


def _control(session, provider, now, *, revision=None, lock=False):
    if lock:
        # SELECT FOR SHARE would require UPDATE privileges. Retain read-only
        # grants and serialize only this short completion with operator stop.
        session.execute(text('SELECT pg_advisory_xact_lock_shared(:namespace,:provider)'),
                        {'namespace': LOCK_NAMESPACE, 'provider': PROVIDER_LOCKS[provider]})
    row = session.get(ProviderExecutionControl, provider, populate_existing=True)
    window = _active(session, provider, now)
    if (row is None or not row.enabled or row.window_id != window.id
            or not row.source_use_verified or not row.exclusive_account_verified
            or not row.approved_at <= now < row.expires_at <= window.verified_until
            or (revision is not None and row.revision != revision)):
        raise QuotaDenied('PROVIDER_STOPPED_OR_APPROVAL_MISSING')
    return row


def approve_execution(target, provider, approval, *, expected_stopped_revision=None):
    """Explicit operator attestation only; never derives evidence or quota.

    Call only after human authorization and actual out-of-band account/source
    review. This module's tests use synthetic attestations on the test database.
    Recovery callers pin expected_stopped_revision: a later stop or an active
    control cannot be overwritten by stale operator review under the provider lock.
    """
    if expected_stopped_revision is not None and not isinstance(expected_stopped_revision,UUID):
        raise ValueError('Typed reviewed stop revision required')
    _target(target, 'migration')
    if type(approval) is not ExecutionApproval:
        raise ValueError('Typed operator approval required')
    engine = build_engine(target.settings)
    try:
        with _locked(engine, target, provider) as (session, now):
            window = _active(session, provider, now)
            if window.id != approval.window_id or not now < approval.expires_at <= window.verified_until:
                raise QuotaDenied('APPROVAL_WINDOW_MISMATCH')
            if window.asa_retained_job_id is not None and expected_stopped_revision!=window.asa_stopped_revision:
                raise QuotaDenied('ASA_EXACT_STOP_REVISION_REQUIRED')
            row = session.get(ProviderExecutionControl, provider)
            if expected_stopped_revision is not None and (row is None or row.enabled
                    or row.revision!=expected_stopped_revision):
                raise QuotaDenied('STOP_REVISION_CHANGED_OR_NOT_STOPPED')
            if row is None:
                row = ProviderExecutionControl(provider_id=provider); session.add(row)
            row.window_id = window.id; row.revision = uuid4(); row.enabled = True
            row.approved_at = now; row.expires_at = approval.expires_at
            row.evidence_id = approval.evidence_id
            row.source_use_verified = row.exclusive_account_verified = True
            session.flush(); revision = row.revision
        return revision
    finally:
        engine.dispose()


def stop_execution(target, provider):
    """Durable cross-worker emergency stop. Does not refund or recall requests."""
    _target(target, 'migration')
    engine = build_engine(target.settings)
    try:
        with _locked(engine, target, provider) as (session, now):
            row = session.get(ProviderExecutionControl, provider)
            if row is None:
                row = ProviderExecutionControl(provider_id=provider); session.add(row)
            row.enabled = False; row.revision = uuid4()
    finally:
        engine.dispose()
