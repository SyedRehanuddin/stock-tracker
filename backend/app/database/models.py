"""The people, and the tables of the first version. Everything except User is unused now; see old_tables."""
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from uuid import UUID

from sqlalchemy import (
    BigInteger, Numeric, Boolean, CheckConstraint, Enum as SAEnum, ForeignKey, ForeignKeyConstraint,
    Index, Integer, String, UniqueConstraint, Uuid, false, func, true, text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from .base import Base, CreatedMixin, IdentityMixin, UTCDateTime, UpdatedMixin, utc_now
from .tracking_schema import ATTEMPT_CHECKS, STREAM_CHECKS
from .old_tables.quotas import ProviderQuotaWindow, ProviderQuotaReservation
from .old_tables.jobs import RealCheckJob, RealCheckBeneficiary
from .old_tables.alerts import TrackingAlertPreference, TrackingAlertDecision


class AccountStatus(StrEnum):
    ACTIVE = "ACTIVE"
    DISABLED = "DISABLED"


class AccountRole(StrEnum):
    MEMBER = "MEMBER"
    ADMIN = "ADMIN"


class Availability(StrEnum):
    AVAILABLE = "AVAILABLE"
    UNAVAILABLE = "UNAVAILABLE"
    UNKNOWN = "UNKNOWN"


class ErrorCode(StrEnum):
    INVALID_IDENTIFIER = "INVALID_IDENTIFIER"
    UNSUPPORTED_IDENTIFIER = "UNSUPPORTED_IDENTIFIER"
    PRODUCT_NOT_FOUND = "PRODUCT_NOT_FOUND"
    TIMEOUT = "TIMEOUT"
    TEMPORARY_FAILURE = "TEMPORARY_FAILURE"
    INVALID_DATA = "INVALID_DATA"
    IDENTITY_MISMATCH = "IDENTITY_MISMATCH"
    UNKNOWN_AVAILABILITY = "UNKNOWN_AVAILABILITY"
    STALE_OBSERVATION = "STALE_OBSERVATION"


class EventType(StrEnum):
    RESTOCK = "RESTOCK"


class SubscriptionStatus(StrEnum):
    ACTIVE = "ACTIVE"
    PAUSED = "PAUSED"


class NotificationType(StrEnum):
    AVAILABILITY_CHANGED = "AVAILABILITY_CHANGED"
    RESTOCK = "RESTOCK"
    TARGET_PRICE = "TARGET_PRICE"


class DeliveryChannel(StrEnum):
    EMAIL = "EMAIL"
    TELEGRAM = "TELEGRAM"
    INTERNAL = "INTERNAL"


class DeliveryState(StrEnum):
    PENDING = "PENDING"
    RETRY = "RETRY"
    DELIVERED = "DELIVERED"
    FAILED = "FAILED"
    CANCELED = "CANCELED"
    TEST_ACCEPTED = "TEST_ACCEPTED"


class NotificationMode(StrEnum):
    CHANGE_ONLY = "CHANGE_ONLY"
    EVERY_CHECK = "EVERY_CHECK"


def enum_type(enum, name):
    # Values match Day 3 string enums; explicit CHECKs keep migrations simple.
    return SAEnum(enum, name=name, native_enum=False, create_constraint=True,
        validate_strings=True, values_callable=lambda values:[v.value for v in values])


class User(IdentityMixin, UpdatedMixin, Base):
    __tablename__ = "users"
    __table_args__ = (
        UniqueConstraint("email", name="uq_users_email"),
        CheckConstraint("scheduler_turn >= 0",name="scheduler_turn"),
        Index("ix_users_scheduler_turn","scheduler_turn","id"),
        CheckConstraint("real_check_turn >= 0", name="real_check_turn"),
        Index("ix_users_real_check_turn", "real_check_turn", "id"),
        CheckConstraint("email = lower(btrim(email)) AND length(email) > 0", name="normalized_email"),
        CheckConstraint("(email_verified_at IS NULL AND email_verified_digest IS NULL) OR (email_verified_at IS NOT NULL AND email_verified_digest IS NOT NULL AND email_verified_digest = encode(sha256(convert_to(email, 'UTF8')), 'hex'))",name='email_verification'),
        CheckConstraint("(email_consented_at IS NULL AND email_authorization_id IS NULL) OR (email_consented_at IS NOT NULL AND email_authorization_id IS NOT NULL AND email_verified_at IS NOT NULL AND email_consented_at >= email_verified_at)",name='email_consent'),
    )
    scheduler_turn: Mapped[int] = mapped_column(BigInteger,nullable=False,default=0,server_default="0")
    real_check_turn: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    email: Mapped[str] = mapped_column(String(320), nullable=False)
    email_verified_at: Mapped[datetime | None] = mapped_column(UTCDateTime(),nullable=True)
    email_verified_digest: Mapped[str | None] = mapped_column(String(64),nullable=True)
    email_consented_at: Mapped[datetime | None] = mapped_column(UTCDateTime(),nullable=True)
    email_authorization_id: Mapped[UUID | None] = mapped_column(Uuid(),nullable=True)
    status: Mapped[AccountStatus] = mapped_column(enum_type(AccountStatus,"account_status"), nullable=False, default=AccountStatus.ACTIVE, server_default="ACTIVE")
    role: Mapped[AccountRole] = mapped_column(enum_type(AccountRole,"account_role"), nullable=False, default=AccountRole.MEMBER, server_default="MEMBER")
    subscriptions: Mapped[list["UserSubscription"]] = relationship(back_populates="user", passive_deletes="all")
    settings: Mapped["UserSettings | None"] = relationship(back_populates="user", uselist=False, passive_deletes="all")

    @validates("email")
    def normalize_email(self, key, value):
        if not isinstance(value,str) or not value.strip():
            raise ValueError("Account identifier must be a non-empty string")
        return value.strip().lower()


class Product(IdentityMixin, CreatedMixin, Base):
    __tablename__ = "products"
    __table_args__ = (
        UniqueConstraint("namespace","external_id","seller_id","delivery_region","condition", name="uq_products_identity_context", postgresql_nulls_not_distinct=True),
        UniqueConstraint("id","simulated", name="uq_products_id_simulated"),
        UniqueConstraint('id','namespace','external_id','delivery_region','simulated', name='uq_products_tracking_reference'),
        CheckConstraint("scheduler_failures BETWEEN 0 AND 6 AND ((scheduler_failures = 0 AND scheduler_retry_at IS NULL) OR (scheduler_failures > 0 AND scheduler_retry_at IS NOT NULL))",name="scheduler_retry"),
        CheckConstraint("namespace = lower(btrim(namespace)) AND length(namespace) > 0",name="namespace"),
        CheckConstraint("external_id = btrim(external_id) AND length(external_id) > 0",name="external_id"),
        CheckConstraint("length(btrim(display_name)) > 0",name="display_name"),
        CheckConstraint("namespace <> 'mock' OR simulated",name="mock_is_simulated"),
        *(CheckConstraint(f"{field} IS NULL OR ({field} = btrim({field}) AND length({field}) > 0)", name=field) for field in ("seller_id","delivery_region","condition")),
    )
    scheduler_failures: Mapped[int] = mapped_column(Integer,nullable=False,default=0,server_default="0")
    scheduler_retry_at: Mapped[datetime | None] = mapped_column(UTCDateTime(),nullable=True)
    namespace: Mapped[str] = mapped_column(String(64),nullable=False)
    external_id: Mapped[str] = mapped_column(String(256),nullable=False)
    seller_id: Mapped[str | None] = mapped_column(String(256),nullable=True)
    delivery_region: Mapped[str | None] = mapped_column(String(256),nullable=True)
    condition: Mapped[str | None] = mapped_column(String(64),nullable=True)
    display_name: Mapped[str] = mapped_column(String(512),nullable=False)
    simulated: Mapped[bool] = mapped_column(Boolean,nullable=False)  # Must be explicit.
    subscriptions: Mapped[list["UserSubscription"]] = relationship(back_populates="product",passive_deletes="all")
    attempts: Mapped[list["StockCheckAttempt"]] = relationship(back_populates="product",passive_deletes="all")


class ObservationStream(IdentityMixin, CreatedMixin, Base):
    """Immutable real-evidence partition; no jobs, subscriptions or event generation."""

    __tablename__ = 'observation_streams'
    __table_args__ = (
        UniqueConstraint('id', 'product_id', name='uq_observation_streams_alert_reference'),
        UniqueConstraint('product_id','provider_id','tracking_context','offer_key','baseline_version', name='uq_observation_streams_context'),
        UniqueConstraint('id','product_id','provider_id','tracking_context', name='uq_observation_streams_attempt_reference'),
        ForeignKeyConstraint(['product_id','namespace','external_id','tracking_context','simulated'],
            ['stocktracker.products.id','stocktracker.products.namespace','stocktracker.products.external_id',
             'stocktracker.products.delivery_region','stocktracker.products.simulated'],
            ondelete='RESTRICT', name='fk_observation_streams_product_scope'),
        *(CheckConstraint(expression, name=name) for name, expression in STREAM_CHECKS.items()),
    )
    product_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    namespace: Mapped[str] = mapped_column(String(64), nullable=False)
    external_id: Mapped[str] = mapped_column(String(10), nullable=False)
    tracking_context: Mapped[str] = mapped_column(String(10), nullable=False)
    simulated: Mapped[bool] = mapped_column(Boolean, nullable=False)
    provider_id: Mapped[str] = mapped_column(String(64), nullable=False)
    # Hash only the existing opaque offer selectors; no new seller information.
    offer_key: Mapped[str] = mapped_column(String(64), nullable=False)
    offer_seller_id: Mapped[str | None] = mapped_column(String(256), nullable=True)
    offer_condition: Mapped[str | None] = mapped_column(String(64), nullable=True)
    baseline_version: Mapped[str] = mapped_column(String(64), nullable=False)


class UserSubscription(IdentityMixin, UpdatedMixin, Base):
    __tablename__ = "user_subscriptions"
    __table_args__ = (
        UniqueConstraint('id','user_id','product_id',name='uq_user_subscriptions_recipient_reference'),
        UniqueConstraint("user_id","product_id",name="uq_user_subscriptions_user_product"),
        CheckConstraint("check_interval_seconds > 0",name="interval"),
        CheckConstraint("label IS NULL OR (length(label) BETWEEN 1 AND 120 AND label = btrim(label) AND label !~ '[[:cntrl:]]')",name="label"),
        Index("ix_user_subscriptions_due","status","next_check_at","id"),
        Index("ix_user_subscriptions_product","product_id"),
    )
    user_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True),ForeignKey("stocktracker.users.id",ondelete="RESTRICT"),nullable=False)
    product_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True),ForeignKey("stocktracker.products.id",ondelete="RESTRICT"),nullable=False)
    label: Mapped[str | None] = mapped_column(String(120),nullable=True)
    status: Mapped[SubscriptionStatus] = mapped_column(enum_type(SubscriptionStatus,"subscription_status"),nullable=False,default=SubscriptionStatus.ACTIVE,server_default="ACTIVE")
    check_interval_seconds: Mapped[int] = mapped_column(Integer,nullable=False,default=900,server_default="900")
    next_check_at: Mapped[datetime] = mapped_column(UTCDateTime(),nullable=False,default=utc_now,server_default=func.now())
    user: Mapped[User] = relationship(back_populates="subscriptions")
    product: Mapped[Product] = relationship(back_populates="subscriptions")
    notifications: Mapped[list["NotificationOutbox"]] = relationship(back_populates="subscription",passive_deletes="all",foreign_keys="NotificationOutbox.subscription_id")


class StockCheckAttempt(IdentityMixin, Base):
    __tablename__ = "stock_check_attempts"
    __table_args__ = (
        UniqueConstraint('id', 'stream_id', 'stream_sequence', name='uq_stock_check_attempts_alert_reference'),
        UniqueConstraint('real_job_id', name='uq_stock_check_attempts_real_job'),
        ForeignKeyConstraint(['real_job_id','stream_id'], ['stocktracker.real_check_jobs.id','stocktracker.real_check_jobs.stream_id'], ondelete='RESTRICT', name='fk_stock_check_attempts_real_job_stream'),
        CheckConstraint('real_job_id IS NULL OR (stream_id IS NOT NULL AND NOT simulated AND mock_sequence IS NULL)', name='real_job'),
        UniqueConstraint("id","product_id","simulated","mock_sequence",name="uq_stock_check_attempts_event_reference"),
        ForeignKeyConstraint(["product_id","simulated"],["stocktracker.products.id","stocktracker.products.simulated"],ondelete="RESTRICT",name="fk_stock_check_attempts_product_simulated"),
        CheckConstraint("check_completed_at >= check_started_at",name="check_order"),
        CheckConstraint("observed_at IS NULL OR observed_at <= check_completed_at",name="observation_order"),
        CheckConstraint("length(btrim(provider_id)) > 0",name="provider"),
        CheckConstraint("provider_id <> 'mock-stock' OR simulated",name="mock_is_simulated"),
        CheckConstraint("(availability = 'UNKNOWN' AND error_code IS NOT NULL) OR (availability IN ('AVAILABLE','UNAVAILABLE') AND error_code IS NULL AND error_details IS NULL AND observed_at IS NOT NULL AND NOT retryable)",name="outcome"),
        CheckConstraint("mock_sequence IS NULL OR (mock_sequence > 0 AND provider_id = 'mock-stock' AND simulated)",name="mock_sequence"),
        CheckConstraint("(price_amount IS NULL AND price_currency IS NULL) OR (price_amount IS NOT NULL AND price_currency IS NOT NULL AND price_amount >= 0 AND price_amount::text NOT IN ('NaN','Infinity','-Infinity') AND price_currency ~ '^[A-Z]{3}$' AND availability IN ('AVAILABLE','UNAVAILABLE'))",name="price"),
        Index("ix_stock_check_attempts_product_time","product_id","check_started_at","id"),
        ForeignKeyConstraint(['stream_id','product_id','provider_id','tracking_context'],
            ['stocktracker.observation_streams.id','stocktracker.observation_streams.product_id',
             'stocktracker.observation_streams.provider_id','stocktracker.observation_streams.tracking_context'],
            ondelete='RESTRICT', name='fk_stock_check_attempts_stream_context'),
        *(CheckConstraint(expression, name=name) for name, expression in ATTEMPT_CHECKS.items()),
        Index('uq_stock_check_attempts_stream_sequence', 'stream_id', 'stream_sequence', unique=True),
    )
    product_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True),nullable=False)
    simulated: Mapped[bool] = mapped_column(Boolean,nullable=False)
    provider_id: Mapped[str] = mapped_column(String(64),nullable=False)
    availability: Mapped[Availability] = mapped_column(enum_type(Availability,"availability"),nullable=False)
    check_started_at: Mapped[datetime] = mapped_column(UTCDateTime(),nullable=False)
    check_completed_at: Mapped[datetime] = mapped_column(UTCDateTime(),nullable=False)
    observed_at: Mapped[datetime | None] = mapped_column(UTCDateTime(),nullable=True)
    error_code: Mapped[ErrorCode | None] = mapped_column(enum_type(ErrorCode,"provider_error_code"),nullable=True)
    mock_sequence: Mapped[int | None] = mapped_column(BigInteger,nullable=True)
    price_amount: Mapped[Decimal | None] = mapped_column(Numeric(asdecimal=True),nullable=True)
    price_currency: Mapped[str | None] = mapped_column(String(3),nullable=True)
    # Only sanitized, bounded operational detail; never raw payloads/URLs/secrets.
    error_details: Mapped[str | None] = mapped_column(String(512),nullable=True)
    retryable: Mapped[bool] = mapped_column(Boolean,nullable=False,default=False,server_default=false())
    stream_id: Mapped[UUID | None] = mapped_column(Uuid(), nullable=True)
    real_job_id: Mapped[UUID | None] = mapped_column(Uuid(), nullable=True)
    stream_sequence: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    tracking_context: Mapped[str | None] = mapped_column(String(10), nullable=True)
    verified_pin: Mapped[str | None] = mapped_column(String(6), nullable=True)
    source_product_name: Mapped[str | None] = mapped_column(String(512), nullable=True)
    image_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    reference_price_amount: Mapped[Decimal | None] = mapped_column(Numeric(asdecimal=True), nullable=True)
    reference_price_currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    reference_price_kind: Mapped[str | None] = mapped_column(String(16), nullable=True)
    customer_rating: Mapped[Decimal | None] = mapped_column(Numeric(asdecimal=True), nullable=True)
    ratings_count: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    product: Mapped[Product] = relationship(back_populates="attempts")


Index('uq_stock_check_attempts_product_sequence',StockCheckAttempt.product_id,
    StockCheckAttempt.mock_sequence.desc().nulls_last(),unique=True)


class StockEvent(IdentityMixin, CreatedMixin, Base):
    __tablename__ = 'stock_events'
    __table_args__ = (
        UniqueConstraint('id','product_id',name='uq_stock_events_product_reference'),
        ForeignKeyConstraint(['product_id','simulated'],['stocktracker.products.id','stocktracker.products.simulated'],ondelete='RESTRICT',name='fk_stock_events_product_simulated'),
        ForeignKeyConstraint(['triggering_observation_id','product_id','simulated','triggering_sequence'],['stocktracker.stock_check_attempts.id','stocktracker.stock_check_attempts.product_id','stocktracker.stock_check_attempts.simulated','stocktracker.stock_check_attempts.mock_sequence'],ondelete='RESTRICT',name='fk_stock_events_trigger'),
        ForeignKeyConstraint(['previous_observation_id','product_id','simulated','previous_sequence'],['stocktracker.stock_check_attempts.id','stocktracker.stock_check_attempts.product_id','stocktracker.stock_check_attempts.simulated','stocktracker.stock_check_attempts.mock_sequence'],ondelete='RESTRICT',name='fk_stock_events_previous'),
        UniqueConstraint('triggering_observation_id',name='uq_stock_events_trigger'),
        CheckConstraint('simulated',name='simulated'),
        CheckConstraint('previous_sequence > 0 AND triggering_sequence = previous_sequence + 1',name='adjacent'),
    )
    product_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True),nullable=False)
    event_type: Mapped[EventType] = mapped_column(enum_type(EventType,'stock_event_type'),nullable=False,default=EventType.RESTOCK,server_default='RESTOCK')
    triggering_observation_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True),nullable=False)
    previous_observation_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True),nullable=False)
    triggering_sequence: Mapped[int] = mapped_column(BigInteger,nullable=False)
    previous_sequence: Mapped[int] = mapped_column(BigInteger,nullable=False)
    simulated: Mapped[bool] = mapped_column(Boolean,nullable=False,default=True,server_default=true())


Index('ix_stock_events_product_sequence',StockEvent.product_id,StockEvent.triggering_sequence.desc(),StockEvent.id.desc())


class TelegramLinkChallenge(Base):
    __tablename__='telegram_link_challenges'
    __table_args__=(
        UniqueConstraint('digest',name='uq_telegram_link_challenges_digest'),
        CheckConstraint("digest ~ '^[0-9a-f]{64}$'",name='digest'),
        CheckConstraint("state IN ('PENDING','CONSUMED','FAILED','CANCELED')",name='state'),
        CheckConstraint("expires_at = created_at + interval '10 minutes'",name='expiry'),
        CheckConstraint('issues BETWEEN 1 AND 5 AND window_started_at <= created_at',name='issuance'),
    )
    user_id: Mapped[UUID] = mapped_column(Uuid(),ForeignKey('stocktracker.users.id',ondelete='RESTRICT'),primary_key=True)
    digest: Mapped[str] = mapped_column(String(64),nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(),nullable=False)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime(),nullable=False)
    window_started_at: Mapped[datetime] = mapped_column(UTCDateTime(),nullable=False)
    issues: Mapped[int] = mapped_column(Integer,nullable=False)
    state: Mapped[str] = mapped_column(String(8),nullable=False)


class TelegramBinding(IdentityMixin, Base):
    __tablename__='telegram_bindings'
    __table_args__=(
        UniqueConstraint('id','user_id',name='uq_telegram_bindings_owner'),
        UniqueConstraint('proof_update_id',name='uq_telegram_bindings_proof'),
        CheckConstraint("provenance = 'TEST_ONLY' AND chat_type = 'private'",name='provenance'),
        CheckConstraint("telegram_user ~ '^TEST_USER_[1-9][0-9]{0,15}$' AND private_chat ~ '^TEST_CHAT_[1-9][0-9]{0,15}$' AND length(telegram_user) <= 26 AND length(private_chat) <= 26",name='fictional_identity'),
        CheckConstraint("substring(telegram_user from 11)::numeric <= 4503599627370495 AND substring(private_chat from 11)::numeric <= 4503599627370495",name='identity_bounds'),
        CheckConstraint('(consented_at IS NULL AND authorization_id IS NULL) OR (consented_at IS NOT NULL AND authorization_id IS NOT NULL AND consented_at >= verified_at)',name='consent'),
        CheckConstraint('revoked_at IS NULL OR revoked_at >= verified_at',name='revocation'),
        Index('uq_telegram_bindings_active_account','user_id',unique=True,postgresql_where=text('revoked_at IS NULL')),
        Index('uq_telegram_bindings_active_chat','private_chat',unique=True,postgresql_where=text('revoked_at IS NULL')),
        Index('uq_telegram_bindings_active_identity','telegram_user',unique=True,postgresql_where=text('revoked_at IS NULL')),
    )
    user_id: Mapped[UUID] = mapped_column(Uuid(),ForeignKey('stocktracker.users.id',ondelete='RESTRICT'),nullable=False)
    telegram_user: Mapped[str] = mapped_column(String(26),nullable=False)
    private_chat: Mapped[str] = mapped_column(String(26),nullable=False)
    chat_type: Mapped[str] = mapped_column(String(7),nullable=False)
    provenance: Mapped[str] = mapped_column(String(9),nullable=False)
    proof_update_id: Mapped[UUID] = mapped_column(Uuid(),nullable=False)
    verified_at: Mapped[datetime] = mapped_column(UTCDateTime(),nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime(),nullable=True)
    consented_at: Mapped[datetime | None] = mapped_column(UTCDateTime(),nullable=True)
    authorization_id: Mapped[UUID | None] = mapped_column(Uuid(),nullable=True)


class NotificationOutbox(IdentityMixin, CreatedMixin, Base):
    __tablename__ = "notification_outbox"
    __table_args__ = (
        UniqueConstraint('event_id','recipient_id','channel',name='uq_notification_outbox_event_recipient_channel'),
        ForeignKeyConstraint(['event_id','product_id'],['stocktracker.stock_events.id','stocktracker.stock_events.product_id'],ondelete='RESTRICT',name='fk_notification_outbox_event_product'),
        ForeignKeyConstraint(['subscription_id','recipient_id','product_id'],['stocktracker.user_subscriptions.id','stocktracker.user_subscriptions.user_id','stocktracker.user_subscriptions.product_id'],ondelete='RESTRICT',name='fk_notification_outbox_recipient_subscription'),
        UniqueConstraint('id','channel','notification_type',name='uq_notification_outbox_attempt_reference'),
        ForeignKeyConstraint(['telegram_binding_id','recipient_id'],['stocktracker.telegram_bindings.id','stocktracker.telegram_bindings.user_id'],ondelete='RESTRICT',name='fk_notification_outbox_telegram_owner'),
        CheckConstraint("((channel = 'INTERNAL' AND notification_type = 'RESTOCK' AND event_id IS NOT NULL AND recipient_id IS NOT NULL AND product_id IS NOT NULL AND source_subscription_id IS NOT NULL AND state IN ('PENDING','CANCELED') AND attempt_count = 0 AND last_attempted_at IS NULL AND delivered_at IS NULL AND email_authorization_id IS NULL AND email_identity_digest IS NULL AND email_verified_at IS NULL AND email_consented_at IS NULL) OR (channel = 'EMAIL' AND notification_type = 'RESTOCK' AND event_id IS NOT NULL AND recipient_id IS NOT NULL AND product_id IS NOT NULL AND source_subscription_id IS NOT NULL AND email_authorization_id IS NOT NULL AND email_identity_digest IS NOT NULL AND email_identity_digest ~ '^[0-9a-f]{64}$' AND email_verified_at IS NOT NULL AND email_consented_at IS NOT NULL AND email_verified_at <= email_consented_at AND email_consented_at <= created_at AND state IN ('PENDING','RETRY','FAILED','CANCELED','TEST_ACCEPTED') AND attempt_count BETWEEN 0 AND 3 AND delivered_at IS NULL AND ((state = 'PENDING' AND (attempt_count = 0 OR dispatch_started_at IS NOT NULL)) OR state = 'CANCELED' OR (state IN ('RETRY','FAILED','TEST_ACCEPTED') AND attempt_count > 0))) OR (channel IN ('EMAIL','TELEGRAM') AND notification_type = 'AVAILABILITY_CHANGED' AND event_id IS NULL AND recipient_id IS NULL AND product_id IS NULL AND source_subscription_id IS NULL AND subscription_id IS NOT NULL AND state <> 'TEST_ACCEPTED' AND email_authorization_id IS NULL AND email_identity_digest IS NULL AND email_verified_at IS NULL AND email_consented_at IS NULL)) AND (telegram_binding_id IS NULL AND telegram_authorization_id IS NULL AND telegram_provenance IS NULL) OR (channel = 'TELEGRAM' AND notification_type = 'RESTOCK' AND event_id IS NOT NULL AND recipient_id IS NOT NULL AND product_id IS NOT NULL AND source_subscription_id IS NOT NULL AND telegram_binding_id IS NOT NULL AND telegram_authorization_id IS NOT NULL AND telegram_provenance IS NOT NULL AND telegram_provenance = 'TEST_ONLY' AND email_authorization_id IS NULL AND email_identity_digest IS NULL AND email_verified_at IS NULL AND email_consented_at IS NULL AND state IN ('PENDING','CANCELED','TEST_ACCEPTED','FAILED') AND delivered_at IS NULL AND ((state = 'PENDING' AND (attempt_count = 0 OR dispatch_started_at IS NOT NULL)) OR (state IN ('TEST_ACCEPTED','FAILED') AND attempt_count = 1) OR (state = 'CANCELED' AND attempt_count BETWEEN 0 AND 1)))",name='purpose'),
        CheckConstraint('subscription_id IS NULL OR source_subscription_id IS NULL OR subscription_id = source_subscription_id',name='source_subscription'),
        CheckConstraint("notification_type <> 'RESTOCK' OR subscription_id IS NOT NULL OR state = 'CANCELED' OR (channel IN ('EMAIL','TELEGRAM') AND state IN ('TEST_ACCEPTED','FAILED'))",name='detached_canceled'),
        Index("ix_notification_outbox_recipient","recipient_id","created_at","id"),
        UniqueConstraint("event_key",name="uq_notification_outbox_event_key"),
        CheckConstraint("length(btrim(event_key)) > 0",name="event_key"),
        CheckConstraint("attempt_count >= 0",name="attempt_count"),
        CheckConstraint("(attempt_count = 0 AND last_attempted_at IS NULL) OR (attempt_count > 0 AND last_attempted_at IS NOT NULL)",name="attempt_history"),
        CheckConstraint("(state = 'DELIVERED' AND delivered_at IS NOT NULL AND attempt_count > 0) OR (state <> 'DELIVERED' AND delivered_at IS NULL)",name="acknowledgement"),
        CheckConstraint("last_attempted_at IS NULL OR last_attempted_at >= created_at",name="attempt_order"),
        CheckConstraint("delivered_at IS NULL OR delivered_at >= last_attempted_at",name="delivery_order"),
        Index("ix_notification_outbox_due","state","available_at","id"),
        Index("ix_notification_outbox_subscription","subscription_id"),
    )
    tracking_decision_id: Mapped[UUID | None] = mapped_column(Uuid(),nullable=True)
    tracking_origin: Mapped[str | None] = mapped_column(String(20),nullable=True)
    delivery_preference_revision: Mapped[UUID | None] = mapped_column(Uuid(),nullable=True)
    subscription_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True),ForeignKey("stocktracker.user_subscriptions.id",ondelete="RESTRICT"),nullable=True)
    event_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True),nullable=True)
    recipient_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True),ForeignKey('stocktracker.users.id',ondelete='RESTRICT'),nullable=True)
    product_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True),nullable=True)
    source_subscription_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True),nullable=True)
    telegram_binding_id: Mapped[UUID | None] = mapped_column(Uuid(),nullable=True)
    telegram_authorization_id: Mapped[UUID | None] = mapped_column(Uuid(),nullable=True)
    telegram_provenance: Mapped[str | None] = mapped_column(String(9),nullable=True)
    email_authorization_id: Mapped[UUID | None] = mapped_column(Uuid(),nullable=True)
    email_identity_digest: Mapped[str | None] = mapped_column(String(64),nullable=True)
    email_verified_at: Mapped[datetime | None] = mapped_column(UTCDateTime(),nullable=True)
    email_consented_at: Mapped[datetime | None] = mapped_column(UTCDateTime(),nullable=True)
    event_key: Mapped[str] = mapped_column(String(128),nullable=False)
    notification_type: Mapped[NotificationType] = mapped_column(enum_type(NotificationType,"notification_type"),nullable=False,default=NotificationType.AVAILABILITY_CHANGED,server_default="AVAILABILITY_CHANGED")
    channel: Mapped[DeliveryChannel] = mapped_column(enum_type(DeliveryChannel,"delivery_channel"),nullable=False,default=DeliveryChannel.EMAIL,server_default="EMAIL")
    state: Mapped[DeliveryState] = mapped_column(enum_type(DeliveryState,"delivery_state"),nullable=False,default=DeliveryState.PENDING,server_default="PENDING")
    available_at: Mapped[datetime] = mapped_column(UTCDateTime(),nullable=False,default=utc_now,server_default=func.now())
    last_attempted_at: Mapped[datetime | None] = mapped_column(UTCDateTime(),nullable=True)
    delivered_at: Mapped[datetime | None] = mapped_column(UTCDateTime(),nullable=True)
    attempt_count: Mapped[int] = mapped_column(Integer,nullable=False,default=0,server_default="0")
    claim_digest: Mapped[str | None] = mapped_column(String(64),nullable=True)
    lease_generation: Mapped[int] = mapped_column(BigInteger,nullable=False,default=0,server_default="0")
    claimed_at: Mapped[datetime | None] = mapped_column(UTCDateTime(),nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime(),nullable=True)
    dispatch_started_at: Mapped[datetime | None] = mapped_column(UTCDateTime(),nullable=True)
    active_attempt_id: Mapped[UUID | None] = mapped_column(Uuid(),nullable=True)
    terminal_reason: Mapped[str | None] = mapped_column(String(32),nullable=True)
    subscription: Mapped[UserSubscription] = relationship(back_populates="notifications",foreign_keys=[subscription_id])


class EmailTestAttempt(IdentityMixin, Base):
    __tablename__='email_test_attempts'
    __table_args__=(
        UniqueConstraint('outbox_id','attempt_number',name='uq_email_test_attempts_number'),
        ForeignKeyConstraint(['outbox_id','channel','notification_type'],['stocktracker.notification_outbox.id','stocktracker.notification_outbox.channel','stocktracker.notification_outbox.notification_type'],ondelete='RESTRICT',name='fk_email_test_attempts_email_work'),
        CheckConstraint("channel = 'EMAIL' AND notification_type = 'RESTOCK'",name='purpose'),
        CheckConstraint('attempt_number BETWEEN 1 AND 3',name='number'),
        CheckConstraint("outcome IN ('TEST_ACCEPTED','TEST_RETRYABLE_FAILURE','TEST_PERMANENT_FAILURE','TEST_AMBIGUOUS')",name='outcome'),
        CheckConstraint('simulated',name='simulated'),
    )
    outbox_id: Mapped[UUID] = mapped_column(Uuid(),nullable=False)
    channel: Mapped[str] = mapped_column(String(8),nullable=False,default='EMAIL',server_default='EMAIL')
    notification_type: Mapped[str] = mapped_column(String(20),nullable=False,default='RESTOCK',server_default='RESTOCK')
    attempt_number: Mapped[int] = mapped_column(Integer,nullable=False)
    attempted_at: Mapped[datetime] = mapped_column(UTCDateTime(),nullable=False)
    outcome: Mapped[str] = mapped_column(String(32),nullable=False)
    simulated: Mapped[bool] = mapped_column(Boolean,nullable=False,default=True,server_default=true())


class UserSettings(UpdatedMixin, Base):
    __tablename__ = "user_settings"
    __table_args__ = (CheckConstraint("default_check_interval_seconds > 0",name="interval"),)
    tracking_email_enabled: Mapped[bool] = mapped_column(Boolean,nullable=False,default=False,server_default=false())
    tracking_telegram_enabled: Mapped[bool] = mapped_column(Boolean,nullable=False,default=False,server_default=false())
    tracking_delivery_revision: Mapped[UUID | None] = mapped_column(Uuid(),nullable=True)
    user_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True),ForeignKey("stocktracker.users.id",ondelete="RESTRICT"),primary_key=True)
    notifications_enabled: Mapped[bool] = mapped_column(Boolean,nullable=False,default=True,server_default=true())
    email_enabled: Mapped[bool] = mapped_column(Boolean,nullable=False,default=True,server_default=true())
    telegram_enabled: Mapped[bool] = mapped_column(Boolean,nullable=False,default=False,server_default=false())
    notification_mode: Mapped[NotificationMode] = mapped_column(enum_type(NotificationMode,"notification_mode"),nullable=False,default=NotificationMode.CHANGE_ONLY,server_default="CHANGE_ONLY")
    default_check_interval_seconds: Mapped[int] = mapped_column(Integer,nullable=False,default=900,server_default="900")
    paused: Mapped[bool] = mapped_column(Boolean,nullable=False,default=False,server_default=false())
    user: Mapped[User] = relationship(back_populates="settings")


# Current lease metadata is bounded to one slot on existing outbox work.
NotificationOutbox.__table__.append_constraint(UniqueConstraint('claim_digest',name='uq_notification_outbox_claim_digest'))
NotificationOutbox.__table__.append_constraint(CheckConstraint('lease_generation >= 0',name='lease_generation'))
NotificationOutbox.__table__.append_constraint(CheckConstraint("notification_type <> 'RESTOCK' OR channel NOT IN ('EMAIL','TELEGRAM') OR (channel = 'EMAIL' AND attempt_count BETWEEN 0 AND 3) OR (channel = 'TELEGRAM' AND attempt_count BETWEEN 0 AND 1)",name='delivery_attempt_limit'))
NotificationOutbox.__table__.append_constraint(CheckConstraint("(claim_digest IS NULL AND claimed_at IS NULL AND lease_expires_at IS NULL AND dispatch_started_at IS NULL AND active_attempt_id IS NULL) OR (claim_digest IS NOT NULL AND claimed_at IS NOT NULL AND lease_expires_at IS NOT NULL AND claim_digest ~ '^[0-9a-f]{64}$' AND lease_generation > 0 AND lease_expires_at >= claimed_at + interval '5 seconds' AND lease_expires_at <= claimed_at + interval '300 seconds' AND notification_type = 'RESTOCK' AND channel IN ('EMAIL','TELEGRAM') AND state IN ('PENDING','RETRY') AND terminal_reason IS NULL AND ((dispatch_started_at IS NULL AND active_attempt_id IS NULL) OR (dispatch_started_at IS NOT NULL AND active_attempt_id IS NOT NULL AND dispatch_started_at >= claimed_at AND dispatch_started_at < lease_expires_at AND last_attempted_at IS NOT NULL AND last_attempted_at = dispatch_started_at AND attempt_count > 0)))",name='lease_shape'))
NotificationOutbox.__table__.append_constraint(CheckConstraint("terminal_reason IS NULL OR (notification_type = 'RESTOCK' AND channel IN ('EMAIL','TELEGRAM') AND ((state = 'TEST_ACCEPTED' AND terminal_reason = 'LOCAL_TEST_ACCEPTED') OR (state = 'CANCELED' AND terminal_reason = 'AUTHORIZATION_REVOKED') OR (state = 'FAILED' AND terminal_reason IN ('PERMANENT_FAILURE','ATTEMPTS_EXHAUSTED','AMBIGUOUS'))))",name='terminal_reason'))
Index('ix_notification_outbox_lease_expiry',NotificationOutbox.lease_expires_at,NotificationOutbox.id,postgresql_where=text('claim_digest IS NOT NULL'))


class NotificationDeliveryAttempt(IdentityMixin, Base):
    """Append-only classified attempt evidence; never another work queue."""
    __tablename__='notification_delivery_attempts'
    __table_args__=(
        UniqueConstraint('outbox_id','attempt_number',name='uq_notification_delivery_attempts_number'),
        UniqueConstraint('outbox_id','generation',name='uq_notification_delivery_attempts_generation'),
        UniqueConstraint('claim_digest',name='uq_notification_delivery_attempts_claim'),
        ForeignKeyConstraint(['outbox_id','channel','notification_type'],['stocktracker.notification_outbox.id','stocktracker.notification_outbox.channel','stocktracker.notification_outbox.notification_type'],ondelete='RESTRICT',name='fk_notification_delivery_attempts_work'),
        CheckConstraint("channel IN ('EMAIL','TELEGRAM') AND notification_type = 'RESTOCK'",name='purpose'),
        CheckConstraint("attempt_number BETWEEN 1 AND 3 AND (channel = 'EMAIL' OR attempt_number = 1)",name='number'),
        CheckConstraint("generation > 0 AND claim_digest ~ '^[0-9a-f]{64}$'",name='claim'),
        CheckConstraint('completed_at >= attempted_at',name='time_order'),
        CheckConstraint("outcome IN ('TEST_ACCEPTED','TEST_RETRYABLE_FAILURE','TEST_PERMANENT_FAILURE','TEST_AMBIGUOUS','TEST_AUTHORIZATION_REVOKED')",name='outcome'),
        CheckConstraint('simulated',name='simulated'),
    )
    outbox_id: Mapped[UUID] = mapped_column(Uuid(),nullable=False)
    channel: Mapped[str] = mapped_column(String(8),nullable=False)
    notification_type: Mapped[str] = mapped_column(String(20),nullable=False,default='RESTOCK',server_default='RESTOCK')
    attempt_number: Mapped[int] = mapped_column(Integer,nullable=False)
    generation: Mapped[int] = mapped_column(BigInteger,nullable=False)
    claim_digest: Mapped[str] = mapped_column(String(64),nullable=False)
    attempted_at: Mapped[datetime] = mapped_column(UTCDateTime(),nullable=False)
    completed_at: Mapped[datetime] = mapped_column(UTCDateTime(),nullable=False)
    outcome: Mapped[str] = mapped_column(String(32),nullable=False)
    simulated: Mapped[bool] = mapped_column(Boolean,nullable=False,default=True,server_default=true())


# Extend only the existing outbox/ledger; preserve literal legacy checks for history.
from .old_tables.outbox import extend as _extend_tracking_notifications
_extend_tracking_notifications(NotificationOutbox,NotificationDeliveryAttempt,UserSettings,TrackingAlertDecision)
