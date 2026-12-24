"""Additive hash-only challenges and provenance-separated ownership evidence."""
from datetime import datetime
from uuid import UUID
from sqlalchemy import CheckConstraint, ForeignKey, Index, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column
from ..database.base import Base, CreatedMixin, IdentityMixin, UTCDateTime


class RecoveryChallenge(IdentityMixin, CreatedMixin, Base):
    __tablename__ = 'account_recovery_challenges'
    __table_args__ = (
        CheckConstraint("purpose IN ('VERIFY_EMAIL','RESET_PASSWORD')", name='purpose'),
        CheckConstraint("token_digest ~ '^[0-9a-f]{64}$' AND email_digest ~ '^[0-9a-f]{64}$' AND credential_digest ~ '^[0-9a-f]{64}$'", name='digests'),
        CheckConstraint("origin = 'OFFLINE_FIXTURE'", name='offline_only'),
        CheckConstraint("state IN ('PENDING','FICTIONAL_ACCEPTED','REJECTED','UNCERTAIN','CONSUMED','SUPERSEDED')", name='state'),
        CheckConstraint("expires_at > created_at AND expires_at <= created_at + interval '15 minutes'", name='expiry'),
        CheckConstraint("(state = 'CONSUMED' AND consumed_at IS NOT NULL AND consumed_at >= created_at AND consumed_at < expires_at) OR (state <> 'CONSUMED' AND consumed_at IS NULL)", name='consumption'),
        Index('ix_account_recovery_owner_purpose', 'user_id', 'purpose'),
        Index('ix_account_recovery_expires', 'expires_at'),
    )
    user_id: Mapped[UUID] = mapped_column(Uuid(), ForeignKey('stocktracker.users.id', ondelete='RESTRICT'), nullable=False)
    purpose: Mapped[str] = mapped_column(String(32), nullable=False)
    token_digest: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    email_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    credential_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    origin: Mapped[str] = mapped_column(String(32), nullable=False)
    state: Mapped[str] = mapped_column(String(32), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    consumed_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)


class AccountEmailProof(Base):
    __tablename__ = 'account_email_proofs'
    __table_args__ = (
        CheckConstraint("email_digest ~ '^[0-9a-f]{64}$'", name='digest'),
        CheckConstraint("origin = 'OFFLINE_FIXTURE'", name='offline_only'),
    )
    user_id: Mapped[UUID] = mapped_column(Uuid(), ForeignKey('stocktracker.users.id', ondelete='RESTRICT'), primary_key=True)
    email_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    verified_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    origin: Mapped[str] = mapped_column(String(32), nullable=False)
