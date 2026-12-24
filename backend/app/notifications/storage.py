"""Internal snapshots in the existing caller transaction; never delivery or backfill."""
from dataclasses import dataclass
from uuid import UUID
from sqlalchemy import case,func,select,update
from datetime import datetime
from sqlalchemy.dialects.postgresql import insert
from ..database.models import User,UserSettings,UserSubscription,NotificationOutbox
from .eligibility import eligible
from ..email_delivery.policy import email_allowed
from ..telegram.service import active_binding,binding_eligible


@dataclass(frozen=True)
class Recipient:
    user_id: UUID
    subscription_id: UUID
    product_id: UUID
    email_authorization_id: UUID | None=None
    email_identity_digest: str | None=None
    email_verified_at: datetime | None=None
    email_consented_at: datetime | None=None
    telegram_binding_id: UUID | None=None
    telegram_authorization_id: UUID | None=None


def capture_recipients(session,product_id):
    """Only the fresh-event caller invokes this, while coordination is held."""
    now=session.scalar(select(func.clock_timestamp()))
    test_target=session.scalar(select(func.current_database()))=='stocktracker_v2_test'
    statement=select(UserSubscription,User,func.coalesce(UserSettings.notifications_enabled,True),
        func.coalesce(UserSettings.paused,False),func.coalesce(UserSettings.email_enabled,True)).join(User,User.id==UserSubscription.user_id).outerjoin(
        UserSettings,UserSettings.user_id==User.id).where(UserSubscription.product_id==product_id).order_by(UserSubscription.user_id)
    for subscription,user,enabled,paused,email_enabled in session.execute(statement.execution_options(yield_per=100)):
        if eligible(user.status,subscription.status,notifications_enabled=enabled,paused=paused):
            email_ok=email_allowed(email=user.email,verified_digest=user.email_verified_digest,
                verified_at=user.email_verified_at,consented_at=user.email_consented_at,
                authorization_id=user.email_authorization_id,email_enabled=email_enabled,now=now)
            binding=active_binding(session,user.id) if test_target else None
            telegram_pref=session.scalar(select(UserSettings.telegram_enabled).where(UserSettings.user_id==user.id))
            telegram_ok=telegram_pref is True and binding_eligible(binding,now)
            yield Recipient(subscription.user_id,subscription.id,product_id,
                user.email_authorization_id if email_ok else None,user.email_verified_digest if email_ok else None,
                user.email_verified_at if email_ok else None,user.email_consented_at if email_ok else None,
                binding.id if telegram_ok else None,binding.authorization_id if telegram_ok else None)


def insert_recipient(session,event_id,recipient):
    statement=insert(NotificationOutbox).values(event_id=event_id,recipient_id=recipient.user_id,
        product_id=recipient.product_id,subscription_id=recipient.subscription_id,
        source_subscription_id=recipient.subscription_id,event_key=f'{event_id}:{recipient.user_id}:INTERNAL',
        notification_type='RESTOCK',channel='INTERNAL',state='PENDING').on_conflict_do_nothing(
        constraint='uq_notification_outbox_event_recipient_channel').returning(NotificationOutbox.id)
    return session.scalar(statement)


def enqueue_snapshot(session,event_id,recipients):
    """Persist already captured evidence, never select a fresh audience on retry.

    This internal primitive is used only for a newly inserted event. Reprocessing
    existing events in record_restock returns before capture, including zero recipients.
    """
    inserted=0
    for recipient in recipients:
        inserted+=insert_recipient(session,event_id,recipient) is not None
        if recipient.email_authorization_id is not None:insert_email_recipient(session,event_id,recipient)
        if recipient.telegram_binding_id is not None:insert_telegram_recipient(session,event_id,recipient)
    return inserted


def insert_email_recipient(session,event_id,recipient):
    statement=insert(NotificationOutbox).values(event_id=event_id,recipient_id=recipient.user_id,
        product_id=recipient.product_id,subscription_id=recipient.subscription_id,
        source_subscription_id=recipient.subscription_id,event_key=f'{event_id}:{recipient.user_id}:EMAIL',
        notification_type='RESTOCK',channel='EMAIL',state='PENDING',created_at=func.clock_timestamp(),
        email_authorization_id=recipient.email_authorization_id,email_identity_digest=recipient.email_identity_digest,
        email_verified_at=recipient.email_verified_at,email_consented_at=recipient.email_consented_at
    ).on_conflict_do_nothing(constraint='uq_notification_outbox_event_recipient_channel').returning(NotificationOutbox.id)
    return session.scalar(statement)


def cancel_subscription(session,subscription_id):
    from sqlalchemy.engine import Connection
    from ..database.session import build_session_factory,session_scope
    if isinstance(session,Connection):
        if not session.in_transaction():session.begin()
        with session_scope(build_session_factory(session)) as unit:return cancel_subscription(unit,subscription_id)
    from ..events.tracking_storage import detach_subscription
    detach_subscription(session, subscription_id)
    # Caller already holds coordination and the owner lock. Preserve all history.
    from ..notification_delivery.storage import cancel_work
    now=session.scalar(select(func.clock_timestamp()))
    jobs=session.scalars(select(NotificationOutbox).where(NotificationOutbox.subscription_id==subscription_id,
        NotificationOutbox.channel.in_(['INTERNAL','EMAIL','TELEGRAM']),NotificationOutbox.notification_type.in_(['RESTOCK','TARGET_PRICE']),
        (NotificationOutbox.event_id.is_not(None) | NotificationOutbox.tracking_decision_id.is_not(None))).order_by(NotificationOutbox.id).with_for_update()
        .execution_options(populate_existing=True)).all()
    for job in jobs:
        if job.channel=='INTERNAL':job.state='CANCELED'
        else:cancel_work(session,job,now)
        job.subscription_id=None
    session.flush()


def insert_telegram_recipient(session,event_id,recipient):
    if session.scalar(select(func.current_database()))!='stocktracker_v2_test':
        raise ValueError('Telegram test snapshots require the isolated database.')
    return session.scalar(insert(NotificationOutbox).values(event_id=event_id,recipient_id=recipient.user_id,
        product_id=recipient.product_id,subscription_id=recipient.subscription_id,
        source_subscription_id=recipient.subscription_id,event_key=f'{event_id}:{recipient.user_id}:TELEGRAM',
        notification_type='RESTOCK',channel='TELEGRAM',state='PENDING',created_at=func.clock_timestamp(),
        telegram_binding_id=recipient.telegram_binding_id,telegram_authorization_id=recipient.telegram_authorization_id,
        telegram_provenance='TEST_ONLY').on_conflict_do_nothing(
            constraint='uq_notification_outbox_event_recipient_channel').returning(NotificationOutbox.id))
