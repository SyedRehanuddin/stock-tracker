"""Fresh fixture decisions only; shares the existing outbox, locks and attempt ledger."""
from datetime import timedelta
from sqlalchemy import select,func
from sqlalchemy.dialects.postgresql import insert
from ..database.models import User,UserSettings,UserSubscription,Product,ObservationStream,StockCheckAttempt,NotificationOutbox,TelegramBinding,NotificationDeliveryAttempt
from ..events.tracking_models import TrackingAlertDecision as Decision,TrackingAlertPreference as Preference
from ..events.tracking_storage import _evidence,_uninterrupted
from ..events.tracking_policy import decide
from ..providers import Price
from ..real_checks.models import RealCheckJob
from ..email_delivery.policy import email_allowed
from ..telegram.service import active_binding,binding_eligible
from ..telegram.contracts import FictionalRecipient
from .tracking_message import render


def isolated(session):
    return session.scalar(select(func.current_database()))=='stocktracker_v2_test'


def channel_proof(session,user,settings,channel,now):
    if user is None or settings is None:return None
    if channel=='EMAIL':
        if (not settings.email_enabled or not user.email.endswith('@example.invalid') or not email_allowed(
            email=user.email,verified_digest=user.email_verified_digest,verified_at=user.email_verified_at,
            consented_at=user.email_consented_at,authorization_id=user.email_authorization_id,email_enabled=True,now=now)):return None
        return dict(email_authorization_id=user.email_authorization_id,email_identity_digest=user.email_verified_digest,
            email_verified_at=user.email_verified_at,email_consented_at=user.email_consented_at)
    binding=active_binding(session,user.id)
    if channel!='TELEGRAM' or not settings.telegram_enabled or not binding_eligible(binding,now):return None
    return dict(telegram_binding_id=binding.id,telegram_authorization_id=binding.authorization_id,telegram_provenance='TEST_ONLY')


def evidence(session,d):
    if d is None or d.origin!='OFFLINE_FIXTURE' or d.delivery_allowed or d.kind not in {'TARGET_PRICE','RESTOCK'}:return None
    product=session.get(Product,d.product_id);stream=session.get(ObservationStream,d.stream_id)
    row=session.get(StockCheckAttempt,d.triggering_observation_id)
    previous=session.get(StockCheckAttempt,d.previous_observation_id) if d.previous_observation_id else None
    job=session.get(RealCheckJob,row.real_job_id) if row and row.real_job_id else None
    old=session.get(RealCheckJob,previous.real_job_id) if previous and previous.real_job_id else None
    if (None in (product,stream,row,previous,job,old) or stream.product_id!=product.id
        or row.stream_id!=stream.id or previous.stream_id!=stream.id
        or row.stream_sequence!=d.triggering_sequence or previous.stream_sequence!=d.previous_sequence
        or job.source_origin!='OFFLINE_FIXTURE' or old.source_origin!='OFFLINE_FIXTURE'
        or row.availability!='AVAILABLE' or not _uninterrupted(session,previous,row,job)):return None
    before=_evidence(product,stream,previous,'OFFLINE_EXECUTION')
    after=_evidence(product,stream,row,'OFFLINE_EXECUTION')
    if before is None or after is None:return None
    target=Price(d.target_price_inr,'INR',False) if d.target_price_inr is not None else None
    if decide(before,after,target=target,restock_enabled=d.restock_enabled,baseline_sequence=d.baseline_sequence).value!=d.kind:return None
    return product,stream,row,previous


def authorized(session,work,now):
    if not isolated(session) or not timedelta(0)<=now-work.created_at<=timedelta(hours=24):return False
    d=session.get(Decision,work.tracking_decision_id)
    sub=session.get(UserSubscription,work.subscription_id) if work.subscription_id else None
    user=session.get(User,work.recipient_id);settings=session.get(UserSettings,work.recipient_id)
    if (d is None or sub is None or user is None or settings is None or user.status!='ACTIVE'
        or sub.status not in {'ACTIVE','PAUSED'} or settings.paused or not settings.notifications_enabled
        or sub.user_id!=user.id or sub.product_id!=work.product_id or sub.id!=work.source_subscription_id
        or d.subscription_id!=sub.id or d.recipient_id!=user.id or d.product_id!=work.product_id
        or d.kind!=work.notification_type or d.origin!=work.tracking_origin
        or settings.tracking_delivery_revision!=work.delivery_preference_revision
        or not getattr(settings,'tracking_'+work.channel.lower()+'_enabled',False)):return False
    preference=session.get(Preference,(sub.id,d.stream_id))
    if preference is None or preference.revision!=d.preference_revision:return False
    proof=channel_proof(session,user,settings,work.channel,now)
    return proof is not None and all(getattr(work,k)==v for k,v in proof.items()) and evidence(session,d) is not None


def enqueue(session,decision_id,now):
    # No replay endpoint. Only a newly inserted terminal decision calls this in
    # its observation transaction; native and development targets return early.
    if not isolated(session):return
    d=session.get(Decision,decision_id)
    if d is None or d.origin!='OFFLINE_FIXTURE' or d.kind not in {'TARGET_PRICE','RESTOCK'}:return
    user=session.get(User,d.recipient_id);settings=session.get(UserSettings,d.recipient_id)
    if settings is None or settings.tracking_delivery_revision is None:return
    for channel in ('EMAIL','TELEGRAM'):
        if not getattr(settings,'tracking_'+channel.lower()+'_enabled'):continue
        proof=channel_proof(session,user,settings,channel,now)
        if proof is None:continue
        work=NotificationOutbox(tracking_decision_id=d.id,tracking_origin='OFFLINE_FIXTURE',
            delivery_preference_revision=settings.tracking_delivery_revision,event_id=None,
            recipient_id=d.recipient_id,product_id=d.product_id,subscription_id=d.subscription_id,
            source_subscription_id=d.source_subscription_id,event_key=f'{d.id}:{d.recipient_id}:{channel}',
            notification_type=d.kind,channel=channel,state='PENDING',created_at=now,**proof)
        if not authorized(session,work,now):continue
        values={c.key:getattr(work,c.key) for c in NotificationOutbox.__table__.c if getattr(work,c.key,None) is not None}
        session.execute(insert(NotificationOutbox).values(**values).on_conflict_do_nothing(constraint='uq_notification_outbox_tracking_channel'))


def message_for(session,work):
    d=session.get(Decision,work.tracking_decision_id);parts=evidence(session,d)
    if parts is None:raise ValueError('Validated adjacent fixture evidence required')
    product,stream,row,previous=parts
    recipient=(session.get(User,work.recipient_id).email if work.channel=='EMAIL' else
        FictionalRecipient(session.get(TelegramBinding,work.telegram_binding_id).telegram_user,
            session.get(TelegramBinding,work.telegram_binding_id).private_chat))
    return render(recipient=recipient,channel=work.channel,kind=d.kind,asin=product.external_id,provider=stream.provider_id,
        pin=product.delivery_region[4:] if stream.provider_id=='clair' else None,
        previous=previous.price_amount if previous.price_currency=='INR' else None,
        current=row.price_amount if row.price_currency=='INR' else None,target=d.target_price_inr,
        occurred_at=row.check_completed_at,attempt_key=f'{work.id}:{work.attempt_count+1}')


def cancel_owner(session,owner,now,channel=None):
    from .storage import cancel_work
    conditions=[NotificationOutbox.recipient_id==owner,NotificationOutbox.tracking_decision_id.is_not(None),NotificationOutbox.state.in_(['PENDING','RETRY'])]
    if channel:conditions.append(NotificationOutbox.channel==channel)
    for job in session.scalars(select(NotificationOutbox).where(*conditions).order_by(NotificationOutbox.id).with_for_update()):cancel_work(session,job,now)


def rate_available(session,work,now):
    if work.tracking_decision_id is None:return True
    # Called under shared coordinator. Count completed attempts and committed
    # in-flight dispatches once; no in-memory limit that resets on restart.
    completed=session.scalar(select(func.count()).select_from(NotificationDeliveryAttempt).join(NotificationOutbox,
        NotificationOutbox.id==NotificationDeliveryAttempt.outbox_id).where(NotificationOutbox.tracking_decision_id.is_not(None),
        NotificationDeliveryAttempt.channel==work.channel,NotificationDeliveryAttempt.attempted_at>now-timedelta(minutes=1)))
    active=session.scalar(select(func.count()).select_from(NotificationOutbox).where(NotificationOutbox.tracking_decision_id.is_not(None),
        NotificationOutbox.channel==work.channel,NotificationOutbox.dispatch_started_at>now-timedelta(minutes=1)))
    in_flight=session.scalar(select(func.count()).select_from(NotificationOutbox).where(NotificationOutbox.tracking_decision_id.is_not(None),
        NotificationOutbox.channel==work.channel,NotificationOutbox.dispatch_started_at.is_not(None)))
    return completed+active<5 and in_flight<5
