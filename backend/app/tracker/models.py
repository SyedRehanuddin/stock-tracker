"""Tables for real price checks. A product is stored once and shared by everyone watching it."""
from datetime import datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import (
    BigInteger, Boolean, CheckConstraint, ForeignKey, Index, Integer, LargeBinary, Numeric, String, Text, UniqueConstraint, Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from ..database.base import Base, CreatedMixin, IdentityMixin, UTCDateTime, utc_now
from .shops import is_flipkart

USER = 'stocktracker.users.id'
ITEM = 'stocktracker.tracker_items.id'


class TrackerItem(IdentityMixin, CreatedMixin, Base):
    """One Amazon.in or Flipkart product and what the last successful check saw."""
    __tablename__ = 'tracker_items'
    __table_args__ = (
        UniqueConstraint('asin', name='uq_tracker_items_asin'),
        CheckConstraint("asin ~ '^([A-Z0-9]{10}|itm[a-z0-9]{13}(-[A-Z0-9]{16})?)$'", name='asin'),
        CheckConstraint('failures >= 0', name='failures'),
        Index('ix_tracker_items_next_check_at', 'next_check_at'),
    )
    asin: Mapped[str] = mapped_column(String(33), nullable=False)  # Amazon's code, or Flipkart's, see shops.py
    name: Mapped[str | None] = mapped_column(String(512))
    image_url: Mapped[str | None] = mapped_column(String(2048))
    price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    list_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    available: Mapped[bool | None] = mapped_column(Boolean)
    rating: Mapped[Decimal | None] = mapped_column(Numeric(2, 1))
    ratings_count: Mapped[int | None] = mapped_column(BigInteger)
    checked_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    next_check_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False, default=utc_now)
    failures: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class TrackerPrice(IdentityMixin, Base):
    """Price history. No price means the product was out of stock."""
    __tablename__ = 'tracker_prices'
    __table_args__ = (Index('ix_tracker_prices_item_id', 'item_id', 'checked_at'),)
    item_id: Mapped[UUID] = mapped_column(Uuid(), ForeignKey(ITEM, ondelete='CASCADE'), nullable=False)
    checked_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    available: Mapped[bool] = mapped_column(Boolean, nullable=False)


class TrackerDetail(Base):
    """The rest of what Amazon's page shows, as cleaned by details.py. Only the newest is kept."""
    __tablename__ = 'tracker_details'
    item_id: Mapped[UUID] = mapped_column(Uuid(), ForeignKey(ITEM, ondelete='CASCADE'), primary_key=True)
    data: Mapped[dict] = mapped_column(JSONB(), nullable=False)
    checked_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)


class TrackerCutout(Base):
    """A product without its background, made once from the shop's photo. See cutouts.py. Not about any person."""
    __tablename__ = 'tracker_cutouts'
    __table_args__ = (
        CheckConstraint('(code IS NULL) = (picture IS NULL)', name='code'),
        CheckConstraint('picture IS NULL OR refused IS NULL', name='answer'),
        CheckConstraint('tries > 0', name='tries'),
        Index('ix_tracker_cutouts_code', 'code'),
    )
    item_id: Mapped[UUID] = mapped_column(Uuid(), ForeignKey(ITEM, ondelete='CASCADE'), primary_key=True)
    photo: Mapped[str] = mapped_column(String(2048), nullable=False)  # The photo it was made from. With a new photo it no longer counts.
    tries: Mapped[int] = mapped_column(Integer, nullable=False)
    asked_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    code: Mapped[str | None] = mapped_column(String(22))  # In its address, made from the picture itself
    picture: Mapped[bytes | None] = mapped_column(LargeBinary(), deferred=True)  # WebP, up to 260 KB. Read only to show it.
    refused: Mapped[str | None] = mapped_column(String(40))  # Why the result was not good enough


class TrackerFact(IdentityMixin, Base):
    """Things that change over time and cannot be asked for later, saved at every check."""
    __tablename__ = 'tracker_facts'
    __table_args__ = (Index('ix_tracker_facts_item_id', 'item_id', 'checked_at'),)
    item_id: Mapped[UUID] = mapped_column(Uuid(), ForeignKey(ITEM, ondelete='CASCADE'), nullable=False)
    checked_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    rank: Mapped[int | None] = mapped_column(Integer)
    rank_in: Mapped[str | None] = mapped_column(String(200))
    seller: Mapped[str | None] = mapped_column(String(200))
    sellers: Mapped[int | None] = mapped_column(Integer)
    bought: Mapped[int | None] = mapped_column(Integer)


class TrackerWatch(IdentityMixin, CreatedMixin, Base):
    """One person following one product."""
    __tablename__ = 'tracker_watches'
    __table_args__ = (
        UniqueConstraint('user_id', 'item_id', name='uq_tracker_watches_user_item'),
        CheckConstraint("pin IS NULL OR pin ~ '^[1-9][0-9]{5}$'", name='pin'),
        CheckConstraint('target_price IS NULL OR target_price > 0', name='target_price'),
        CheckConstraint('other_id <> item_id', name='other_id'),
        Index('ix_tracker_watches_item_id', 'item_id'),
        Index('ix_tracker_watches_other_id', 'other_id'),
    )
    user_id: Mapped[UUID] = mapped_column(Uuid(), ForeignKey(USER, ondelete='CASCADE'), nullable=False)
    item_id: Mapped[UUID] = mapped_column(Uuid(), ForeignKey(ITEM, ondelete='CASCADE'), nullable=False)
    # The same product at the other shop, once the person said that it is the same. See compare.py.
    other_id: Mapped[UUID | None] = mapped_column(Uuid(), ForeignKey(ITEM, ondelete='SET NULL'))
    pin: Mapped[str | None] = mapped_column(String(6))
    target_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    # Price of the last target alert, so the same price is not announced twice.
    alerted_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    # General price at which the PIN check said "not at your address". Not asked again unless it falls further.
    # One for each shop, because one can deliver there while the other does not.
    pin_rejected_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    flipkart_rejected_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    # No messages about this product. Its price is still checked and saved.
    paused: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text('false'))

    def rejected(self, code):
        return self.flipkart_rejected_price if is_flipkart(code) else self.pin_rejected_price

    def reject(self, code, price):
        setattr(self, 'flipkart_rejected_price' if is_flipkart(code) else 'pin_rejected_price', price)

    def forget_alerts(self):
        """After a change by the person, every price is news again."""
        self.alerted_price = self.pin_rejected_price = self.flipkart_rejected_price = None


class TrackerPurchase(IdentityMixin, CreatedMixin, Base):
    """Something a person bought, with what we knew about its price on that day."""
    __tablename__ = 'tracker_purchases'
    __table_args__ = (
        CheckConstraint('paid > 0', name='paid'),
        Index('ix_tracker_purchases_user_id', 'user_id'),
        Index('ix_tracker_purchases_item_id', 'item_id'),
    )
    user_id: Mapped[UUID] = mapped_column(Uuid(), ForeignKey(USER, ondelete='CASCADE'), nullable=False)
    item_id: Mapped[UUID] = mapped_column(Uuid(), ForeignKey(ITEM, ondelete='CASCADE'), nullable=False)
    paid: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    usual: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    lowest: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    highest: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    days: Mapped[int] = mapped_column(Integer, nullable=False)
    # Until then its price is still checked, because it may be possible to return it.
    follow_until: Mapped[datetime | None] = mapped_column(UTCDateTime())
    told_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))


class TrackerShare(CreatedMixin, Base):
    """The public link of one watched product. It goes with the watch, and a new link always gets a new code."""
    __tablename__ = 'tracker_shares'
    __table_args__ = (
        UniqueConstraint('code', name='uq_tracker_shares_code'),
        CheckConstraint("code ~ '^[A-Za-z0-9]{22}$'", name='code'),
    )
    watch_id: Mapped[UUID] = mapped_column(Uuid(), ForeignKey('stocktracker.tracker_watches.id', ondelete='CASCADE'), primary_key=True)
    code: Mapped[str] = mapped_column(String(22), nullable=False)


class TrackerAlert(IdentityMixin, CreatedMixin, Base):
    """A message to deliver by Telegram, email or both. Kept until sent, so a failed send is tried again."""
    __tablename__ = 'tracker_alerts'
    __table_args__ = (
        CheckConstraint('attempts >= 0', name='attempts'),
        Index('ix_tracker_alerts_unsent', 'sent_at', 'created_at'),
    )
    user_id: Mapped[UUID] = mapped_column(Uuid(), ForeignKey(USER, ondelete='CASCADE'), nullable=False)
    message: Mapped[str] = mapped_column(Text(), nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    sent_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    mail_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text('0'))
    mailed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())


class TrackerTelegram(Base):
    """A person's Telegram chat, plus the one-time code that links it."""
    __tablename__ = 'tracker_telegram'
    __table_args__ = (UniqueConstraint('code_digest', name='uq_tracker_telegram_code_digest'),)
    user_id: Mapped[UUID] = mapped_column(Uuid(), ForeignKey(USER, ondelete='CASCADE'), primary_key=True)
    chat_id: Mapped[int | None] = mapped_column(BigInteger)
    code_digest: Mapped[str | None] = mapped_column(String(64))
    code_expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime())


class TrackerEmail(Base):
    """A person who confirmed that the address of their account is theirs. Alerts are emailed while `since` is set."""
    __tablename__ = 'tracker_emails'
    user_id: Mapped[UUID] = mapped_column(Uuid(), ForeignKey(USER, ondelete='CASCADE'), primary_key=True)
    confirmed_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    since: Mapped[datetime | None] = mapped_column(UTCDateTime())  # Older alerts are not emailed.


class TrackerChoices(Base):
    """What a person wants to hear about besides their target and restocks. No row means nothing more."""
    __tablename__ = 'tracker_choices'
    __table_args__ = (CheckConstraint('num_nonnulls(quiet_from, quiet_until) IN (0, 2) AND quiet_from BETWEEN 0 AND 23 '
                                      'AND quiet_until BETWEEN 0 AND 23 AND quiet_from <> quiet_until', name='quiet'),)
    user_id: Mapped[UUID] = mapped_column(Uuid(), ForeignKey(USER, ondelete='CASCADE'), primary_key=True)
    lowest: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text('false'))
    big_drop: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text('false'))
    new_seller: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text('false'))
    # When the weekly summary was turned on or last made. Empty means off.
    weekly_since: Mapped[datetime | None] = mapped_column(UTCDateTime())
    # Whole hours in India. Messages made in between wait until quiet_until.
    quiet_from: Mapped[int | None] = mapped_column(Integer)
    quiet_until: Mapped[int | None] = mapped_column(Integer)


class TrackerBotUpdate(CreatedMixin, Base):
    """Telegram sends a message again when an answer was slow, so handled ones are remembered for two days."""
    __tablename__ = 'tracker_bot_updates'
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)


class TrackerUsage(Base):
    """How often something limited was used, such as 'brightdata:2026-12'."""
    __tablename__ = 'tracker_usage'
    __table_args__ = (CheckConstraint('used >= 0', name='used'),)
    name: Mapped[str] = mapped_column(String(100), primary_key=True)
    used: Mapped[int] = mapped_column(Integer, nullable=False)
