"""Authenticated owner operations; no public provider-confirmation shortcut."""
from datetime import timedelta
from uuid import uuid4
from sqlalchemy import select,update,func
from sqlalchemy.engine import Connection
from ..auth.service import AuthFailure
from ..database.models import TelegramBinding,TelegramLinkChallenge,NotificationOutbox
from ..database.session import build_session_factory,session_scope
from ..notifications.coordination import coordinate
from .contracts import new_challenge,challenge_digest


def active_binding(session,user_id):
    return session.scalar(select(TelegramBinding).where(TelegramBinding.user_id==user_id,TelegramBinding.revoked_at.is_(None)))


def cancel_pending(session,user_id):
    if isinstance(session,Connection):
        # Preserve the existing caller-owned Connection contract. A bound Session
        # joins its active transaction without committing that outer transaction.
        if not session.in_transaction():session.begin()
        with session_scope(build_session_factory(session)) as unit:return cancel_pending(unit,user_id)
    from ..notification_delivery.storage import cancel_work
    now=session.scalar(select(func.clock_timestamp()))
    jobs=session.scalars(select(NotificationOutbox).where(NotificationOutbox.recipient_id==user_id,
        NotificationOutbox.channel=='TELEGRAM',NotificationOutbox.notification_type=='RESTOCK',
        NotificationOutbox.state=='PENDING').order_by(NotificationOutbox.id).with_for_update()
        .execution_options(populate_existing=True)).all()
    for job in jobs:cancel_work(session,job,now)
    from ..notification_delivery.tracking_work import cancel_owner
    cancel_owner(session,user_id,now,'TELEGRAM')
    session.flush()


def binding_eligible(binding,now):
    return (binding is not None and binding.provenance=='TEST_ONLY' and binding.chat_type=='private'
        and binding.revoked_at is None and binding.authorization_id is not None
        and binding.consented_at is not None and binding.verified_at<=binding.consented_at<=now)


class TelegramService:
    def __init__(self,auth):self.auth=auth
    def _scope(self):return session_scope(build_session_factory(self.auth.engine))

    def start(self,token):
        with self._scope() as session:
            coordinate(session)
            owner=self.auth.authenticate_in_session(session,token,lock=True).account.id
            now=session.scalar(select(func.clock_timestamp()))
            challenge=session.get(TelegramLinkChallenge,owner)
            if challenge is not None and challenge.window_started_at>now-timedelta(hours=1) and challenge.issues>=5:
                raise AuthFailure(429,'Too many link challenges. Try again later.',{'Retry-After':'3600'})
            secret=new_challenge()
            if challenge is None:
                challenge=TelegramLinkChallenge(user_id=owner,window_started_at=now,issues=0)
                session.add(challenge)
            if challenge.window_started_at<=now-timedelta(hours=1):
                challenge.window_started_at=now;challenge.issues=0
            challenge.issues+=1;challenge.digest=challenge_digest(secret);challenge.state='PENDING'
            challenge.created_at=now;challenge.expires_at=now+timedelta(minutes=10)
            session.flush()
            result={'status':'AWAITING_TRUSTED_CONFIRMATION','challenge':secret,'expires_at':challenge.expires_at,
                'externally_deliverable':False}
        return result

    def status(self,token):
        with self._scope() as session:
            owner=self.auth.authenticate_in_session(session,token).account.id
            now=session.scalar(select(func.clock_timestamp()))
            challenge=session.get(TelegramLinkChallenge,owner);binding=active_binding(session,owner)
            state='NONE' if challenge is None else ('EXPIRED' if challenge.state=='PENDING' and challenge.expires_at<=now else challenge.state)
            return {'challenge_state':state,'binding':'TEST_ONLY' if binding else 'NONE',
                'consented':binding_eligible(binding,now),'externally_deliverable':False}

    def consent(self,token,enabled):
        with self._scope() as session:
            coordinate(session)
            owner=self.auth.authenticate_in_session(session,token,lock=True).account.id
            binding=active_binding(session,owner)
            if enabled and binding is None:raise AuthFailure(409,'An active binding is required.')
            if binding is not None:
                if enabled and binding.consented_at is None:
                    binding.consented_at=session.scalar(select(func.clock_timestamp()));binding.authorization_id=uuid4()
                elif not enabled:
                    binding.consented_at=None;binding.authorization_id=None
            if not enabled:cancel_pending(session,owner)
        return {'consented':enabled,'externally_deliverable':False}

    def revoke(self,token):
        with self._scope() as session:
            coordinate(session)
            owner=self.auth.authenticate_in_session(session,token,lock=True).account.id
            binding=active_binding(session,owner)
            if binding is not None:binding.revoked_at=session.scalar(select(func.clock_timestamp()))
            challenge=session.get(TelegramLinkChallenge,owner)
            if challenge is not None and challenge.state=='PENDING':challenge.state='CANCELED'
            cancel_pending(session,owner)
        return {'binding':'NONE','consented':False,'externally_deliverable':False}
