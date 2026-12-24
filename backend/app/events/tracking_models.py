"""Context preferences and terminal offline decisions, never delivery work."""
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import BigInteger, Boolean, CheckConstraint, ForeignKey, ForeignKeyConstraint, Index, Numeric, String, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from ..database.base import Base, CreatedMixin, IdentityMixin, UpdatedMixin

MONEY_CHECK = "target_price_inr IS NULL OR (target_price_inr >= 0 AND target_price_inr::text NOT IN ('NaN','Infinity','-Infinity'))"


class TrackingAlertPreference(UpdatedMixin, Base):
    __tablename__ = 'tracking_alert_preferences'
    __table_args__ = (
        ForeignKeyConstraint(['subscription_id', 'recipient_id', 'product_id'],
            ['stocktracker.user_subscriptions.id', 'stocktracker.user_subscriptions.user_id', 'stocktracker.user_subscriptions.product_id'],
            name='fk_tracking_alert_preferences_owner', ondelete='CASCADE'),
        ForeignKeyConstraint(['stream_id', 'product_id'],
            ['stocktracker.observation_streams.id', 'stocktracker.observation_streams.product_id'],
            name='fk_tracking_alert_preferences_stream', ondelete='RESTRICT'),
        CheckConstraint(MONEY_CHECK, name='target'),
        CheckConstraint('baseline_sequence >= 0', name='baseline'),
        CheckConstraint('isfinite(created_at) AND isfinite(updated_at) AND updated_at >= created_at', name='time'),
    )
    subscription_id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True)
    stream_id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True)
    recipient_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    product_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    revision: Mapped[UUID] = mapped_column(Uuid(), nullable=False, default=uuid4)
    baseline_sequence: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default='0')
    target_price_inr: Mapped[Decimal | None] = mapped_column(Numeric(), nullable=True)
    restock_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default='false')


class TrackingAlertDecision(IdentityMixin, CreatedMixin, Base):
    __tablename__ = 'tracking_alert_decisions'
    __table_args__ = (
        UniqueConstraint('source_subscription_id', 'stream_id', 'triggering_observation_id', name='uq_tracking_alert_decisions_identity'),
        ForeignKeyConstraint(['subscription_id', 'recipient_id', 'product_id'],
            ['stocktracker.user_subscriptions.id', 'stocktracker.user_subscriptions.user_id', 'stocktracker.user_subscriptions.product_id'],
            name='fk_tracking_alert_decisions_owner', ondelete='RESTRICT'),
        ForeignKeyConstraint(['stream_id', 'product_id'],
            ['stocktracker.observation_streams.id', 'stocktracker.observation_streams.product_id'],
            name='fk_tracking_alert_decisions_stream', ondelete='RESTRICT'),
        ForeignKeyConstraint(['triggering_observation_id', 'stream_id', 'triggering_sequence'],
            ['stocktracker.stock_check_attempts.id', 'stocktracker.stock_check_attempts.stream_id', 'stocktracker.stock_check_attempts.stream_sequence'],
            name='fk_tracking_alert_decisions_current', ondelete='RESTRICT'),
        ForeignKeyConstraint(['previous_observation_id', 'stream_id', 'previous_sequence'],
            ['stocktracker.stock_check_attempts.id', 'stocktracker.stock_check_attempts.stream_id', 'stocktracker.stock_check_attempts.stream_sequence'],
            name='fk_tracking_alert_decisions_previous', ondelete='RESTRICT'),
        CheckConstraint('subscription_id IS NULL OR subscription_id = source_subscription_id', name='subscription'),
        CheckConstraint("origin IN ('OFFLINE_FIXTURE','NATIVE_HTTPS') AND NOT delivery_allowed", name='offline_only'),
        CheckConstraint(MONEY_CHECK, name='target'),
        CheckConstraint('baseline_sequence >= 0 AND triggering_sequence > baseline_sequence', name='baseline'),
        CheckConstraint('(previous_observation_id IS NULL AND previous_sequence IS NULL) OR (previous_observation_id IS NOT NULL AND previous_sequence IS NOT NULL AND previous_sequence > 0 AND triggering_sequence = previous_sequence + 1 AND previous_observation_id <> triggering_observation_id)', name='previous'),
        CheckConstraint("kind IN ('NO_ALERT','ALREADY_MET','TARGET_PRICE','RESTOCK') AND (kind NOT IN ('TARGET_PRICE','RESTOCK') OR (previous_observation_id IS NOT NULL AND previous_sequence > baseline_sequence)) AND (kind NOT IN ('TARGET_PRICE','ALREADY_MET') OR target_price_inr IS NOT NULL) AND (kind <> 'RESTOCK' OR restock_enabled)", name='kind'),
        CheckConstraint('isfinite(created_at)', name='time'),
        Index('ix_tracking_alert_decisions_recipient', 'recipient_id', 'created_at', 'id'),
    )
    subscription_id: Mapped[UUID | None] = mapped_column(Uuid(), nullable=True)
    source_subscription_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    recipient_id: Mapped[UUID] = mapped_column(Uuid(), ForeignKey('stocktracker.users.id', ondelete='RESTRICT'), nullable=False)
    product_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    stream_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    triggering_observation_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    triggering_sequence: Mapped[int] = mapped_column(BigInteger, nullable=False)
    previous_observation_id: Mapped[UUID | None] = mapped_column(Uuid(), nullable=True)
    previous_sequence: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    preference_revision: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    baseline_sequence: Mapped[int] = mapped_column(BigInteger, nullable=False)
    target_price_inr: Mapped[Decimal | None] = mapped_column(Numeric(), nullable=True)
    restock_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    origin: Mapped[str] = mapped_column(String(20), nullable=False, default='OFFLINE_FIXTURE', server_default='OFFLINE_FIXTURE')
    delivery_allowed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default='false')
