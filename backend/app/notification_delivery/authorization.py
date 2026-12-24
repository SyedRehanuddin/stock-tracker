"""Current channel authorization, independent of the lease and transport machinery."""
from datetime import timedelta
from ..database.models import User,Product,UserSubscription,UserSettings,StockEvent,TelegramBinding
from ..notifications.eligibility import eligible
from ..email_delivery.policy import email_allowed
from ..telegram.service import binding_eligible
from ..telegram.contracts import FictionalRecipient
from ..providers.models import ProductIdentity,OfferContext
from ..watchlist.catalog import resolve


def authorized(session,job,now):
    if job.tracking_decision_id is not None:
        from .tracking_work import authorized as tracking_authorized
        return tracking_authorized(session,job,now)
    user=session.get(User,job.recipient_id)
    sub=session.get(UserSubscription,job.subscription_id) if job.subscription_id else None
    product=session.get(Product,job.product_id);event=session.get(StockEvent,job.event_id)
    settings=session.get(UserSettings,job.recipient_id)
    if user is None or sub is None or product is None or event is None:return False
    if (sub.user_id!=user.id or sub.product_id!=product.id or sub.id!=job.source_subscription_id
        or event.product_id!=product.id or event.event_type!='RESTOCK' or not event.simulated
        or not product.simulated or not timedelta(0)<=now-job.created_at<=timedelta(hours=24)):
        return False
    if not eligible(user.status,sub.status,notifications_enabled=True if settings is None else settings.notifications_enabled,
        paused=False if settings is None else settings.paused):return False
    fixture=resolve(ProductIdentity(product.namespace,product.external_id),
        OfferContext(product.seller_id,product.delivery_region,product.condition))
    if fixture is None or fixture.name!=product.display_name:return False
    if job.channel=='EMAIL':
        if (job.email_authorization_id!=user.email_authorization_id or job.email_identity_digest!=user.email_verified_digest
            or job.email_verified_at!=user.email_verified_at or job.email_consented_at!=user.email_consented_at):return False
        return user.email.endswith('@example.invalid') and email_allowed(email=user.email,verified_digest=user.email_verified_digest,
            verified_at=user.email_verified_at,consented_at=user.email_consented_at,authorization_id=user.email_authorization_id,
            email_enabled=True if settings is None else settings.email_enabled,now=now)
    if job.channel=='TELEGRAM':
        binding=session.get(TelegramBinding,job.telegram_binding_id)
        return (settings is not None and settings.telegram_enabled and binding_eligible(binding,now)
            and binding.user_id==user.id and binding.authorization_id==job.telegram_authorization_id
            and job.telegram_provenance=='TEST_ONLY')
    return False


def message_for(session,job):
    if job.tracking_decision_id is not None:
        from .tracking_work import message_for as tracking_message
        return tracking_message(session,job)
    product=session.get(Product,job.product_id)
    key=f'{job.id}:{job.attempt_count+1}'
    if job.channel=='EMAIL':
        from ..email_delivery.template import render_restock
        return render_restock(recipient=session.get(User,job.recipient_id).email,product_name=product.display_name,attempt_key=key)
    from ..telegram.transport import render_restock
    binding=session.get(TelegramBinding,job.telegram_binding_id)
    return render_restock(FictionalRecipient(binding.telegram_user,binding.private_chat),product.display_name,key)
