"""Private preferences/history, never recipient verification or dispatch."""
from uuid import uuid4
from sqlalchemy import select,func
from ..auth.service import AuthFailure
from ..database.models import User,UserSettings,NotificationOutbox,StockCheckAttempt,Product,ObservationStream,TelegramBinding
from ..database.session import build_session_factory,session_scope
from ..notifications.coordination import coordinate
from ..events.tracking_models import TrackingAlertDecision
from ..email_delivery.policy import contact_digest
from ..telegram.service import active_binding,binding_eligible
from ..real_checks.monitoring_readiness import MonitoringReadiness
from .tracking_work import cancel_owner,isolated,channel_proof
from .storage import cancel_work


def preferences(row):
    return dict(email_enabled=row.tracking_email_enabled if row else False,
        telegram_enabled=row.tracking_telegram_enabled if row else False,
        revision=row.tracking_delivery_revision if row else None)


def flags():return dict(offline_only=True,external_delivery_enabled=False)


class DeliveryPreferences:
    def __init__(self,auth):self.auth=auth

    def set(self,token,*,email_enabled,telegram_enabled):
        if type(email_enabled) is not bool or type(telegram_enabled) is not bool:raise AuthFailure(422,'Explicit channel choices required.')
        with session_scope(build_session_factory(self.auth.engine)) as session:
            coordinate(session);owner=self.auth.authenticate_in_session(session,token,lock=True).account.id
            row=session.get(UserSettings,owner)
            if row is None:
                row=UserSettings(user_id=owner,tracking_email_enabled=False,tracking_telegram_enabled=False);session.add(row)
            if row.tracking_email_enabled!=email_enabled or row.tracking_telegram_enabled!=telegram_enabled:
                now=session.scalar(select(func.clock_timestamp()));cancel_owner(session,owner,now)
                row.tracking_email_enabled=email_enabled;row.tracking_telegram_enabled=telegram_enabled
                row.tracking_delivery_revision=uuid4()
            session.flush();self.auth.authenticate_in_session(session,token,lock=True)
            return dict(**flags(),preferences=preferences(row))

    def read(self,token):
        with MonitoringReadiness(self.auth).authenticated(token) as (session,owner):
            user=session.get(User,owner);settings=session.get(UserSettings,owner);now=session.scalar(select(func.clock_timestamp()))
            channels={}
            for channel in ('EMAIL','TELEGRAM'):
                enabled=getattr(settings,'tracking_'+channel.lower()+'_enabled',False) if settings else False
                binding=active_binding(session,owner) if channel=='TELEGRAM' else None
                if channel=='EMAIL':
                    verified=(user.email_verified_digest==contact_digest(user.email) and user.email_verified_at is not None)
                    consented=verified and user.email_consented_at is not None and user.email_verified_at<=user.email_consented_at<=now
                    approved=consented and user.email_authorization_id is not None
                else:
                    verified=binding is not None and binding.provenance=='TEST_ONLY' and binding.verified_at<=now
                    consented=verified and binding.consented_at is not None and binding.verified_at<=binding.consented_at<=now
                    approved=consented and binding.authorization_id is not None
                test_ready=(isolated(session) and user.status=='ACTIVE' and settings is not None
                    and not settings.paused and settings.notifications_enabled
                    and channel_proof(session,user,settings,channel,now) is not None)
                reason=('CHANNEL_DISABLED' if not enabled else 'RECIPIENT_VERIFICATION_REQUIRED' if not verified else
                    'OWNER_CONSENT_REQUIRED' if not consented else 'OPERATOR_AUTHORIZATION_REQUIRED' if not approved else
                    'TEST_READY' if test_ready else 'REAL_DELIVERY_DISABLED')
                channels[channel]=dict(preference_enabled=enabled,recipient_verified=bool(verified),recipient_consented=bool(consented),
                    authorization_present=bool(approved),provenance='TEST_ONLY' if test_ready else 'NONE',reason=reason)
            rows=session.scalars(select(NotificationOutbox).where(NotificationOutbox.recipient_id==owner,
                NotificationOutbox.channel.in_(['EMAIL','TELEGRAM']),NotificationOutbox.notification_type.in_(['RESTOCK','TARGET_PRICE']),
                (NotificationOutbox.tracking_origin=='OFFLINE_FIXTURE') | (NotificationOutbox.event_id.is_not(None)))
                .order_by(NotificationOutbox.created_at.desc(),NotificationOutbox.id).limit(21)).all()
            items=[]
            for work in rows[:20]:
                d=session.get(TrackingAlertDecision,work.tracking_decision_id) if work.tracking_decision_id else None
                row=session.get(StockCheckAttempt,d.triggering_observation_id) if d else None
                product=session.get(Product,work.product_id);stream=session.get(ObservationStream,d.stream_id) if d else None
                items.append(dict(id=work.id,kind=work.notification_type,channel=work.channel,state=work.state,
                    attempt_count=work.attempt_count,created_at=work.created_at,available_at=work.available_at,
                    terminal_reason=work.terminal_reason,origin='OFFLINE_FIXTURE' if d else 'MOCK',
                    product=dict(asin=product.external_id if d else None,pin=product.delivery_region[4:] if d and stream.provider_id=='clair' else None,
                        provider=stream.provider_id if d else 'mock-stock'),
                    check_completed_at=row.check_completed_at if row else None,
                    price=dict(amount=format(row.price_amount,'f'),currency='INR') if row and row.price_currency=='INR' and row.price_amount is not None else None,
                    can_cancel=work.state in {'PENDING','RETRY'}))
            return dict(**flags(),real_delivery_authorized=False,preferences=preferences(settings),channels=channels,
                items=items,history_limit=20,has_more=len(rows)>20)

    def cancel(self,token,job_id):
        with session_scope(build_session_factory(self.auth.engine)) as session:
            coordinate(session);owner=self.auth.authenticate_in_session(session,token,lock=True).account.id
            work=session.scalar(select(NotificationOutbox).where(NotificationOutbox.id==job_id,
                NotificationOutbox.recipient_id==owner,NotificationOutbox.channel.in_(['EMAIL','TELEGRAM']),
                (NotificationOutbox.tracking_origin=='OFFLINE_FIXTURE') | (NotificationOutbox.event_id.is_not(None))).with_for_update())
            if work is None:raise AuthFailure(404,'Notification not found.')
            cancel_work(session,work,session.scalar(select(func.clock_timestamp())));session.flush()
            self.auth.authenticate_in_session(session,token,lock=True)
            return dict(**flags(),id=work.id,state=work.state)
