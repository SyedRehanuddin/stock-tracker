"""Authentication tables extend, but never replace, the original six tables."""
from datetime import datetime
from uuid import UUID
from sqlalchemy import CheckConstraint, ForeignKey, Index, Integer, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column
from ..database.base import Base, CreatedMixin, IdentityMixin, UTCDateTime
from ..database import models as business_models  # Register referenced users declaration.


UNKNOWN_PEER = 'unknown-peer'  # The visitor's address did not arrive, so nothing can be counted for one visitor.


class PasswordCredential(CreatedMixin, Base):
    __tablename__ = 'password_credentials'
    __table_args__ = (CheckConstraint("password_hash LIKE '$argon2id$%' AND length(password_hash) > 40", name='argon2id'),)
    user_id: Mapped[UUID] = mapped_column(Uuid(), ForeignKey('stocktracker.users.id', ondelete='RESTRICT'), primary_key=True)
    password_hash: Mapped[str] = mapped_column(String(512), nullable=False)


class AuthSession(IdentityMixin, CreatedMixin, Base):
    __tablename__ = 'auth_sessions'
    __table_args__ = (
        CheckConstraint("token_digest ~ '^[0-9a-f]{64}$'", name='digest'),
        CheckConstraint('expires_at > created_at', name='expiry'),
        CheckConstraint('revoked_at IS NULL OR revoked_at >= created_at', name='revocation'),
        Index('ix_auth_sessions_user_id', 'user_id'),
        Index('ix_auth_sessions_expires_at', 'expires_at'),
    )
    user_id: Mapped[UUID] = mapped_column(Uuid(), ForeignKey('stocktracker.users.id', ondelete='RESTRICT'), nullable=False)
    token_digest: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)


class AuthRateLimit(Base):
    __tablename__ = 'auth_rate_limits'
    __table_args__ = (
        CheckConstraint("key_digest ~ '^[0-9a-f]{64}$'", name='digest'),
        CheckConstraint('attempts > 0', name='attempts'),
        Index('ix_auth_rate_limits_window_started_at', 'window_started_at'),
    )
    key_digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    window_started_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False)
