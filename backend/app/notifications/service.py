"""Safe internal diagnostics and owner history; no delivery authorization or worker."""
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID
from sqlalchemy import func,select
from ..database.models import NotificationOutbox,StockEvent,User,UserSubscription,UserSettings,DeliveryState
from ..database.session import build_session_factory,session_scope
from ..auth.service import AuthFailure
from .eligibility import eligible


@dataclass(frozen=True)
class PendingWork:
    id: UUID
    event_id: UUID
    recipient_id: UUID
    source_subscription_id: UUID
    product_id: UUID
    state: str
    created_at: datetime
    channel: str
    eligible_now: bool
    externally_deliverable: bool=False


def _limit(limit):
    if type(limit) is not int or not 1<=limit<=100:raise ValueError('Notification limit must be 1 to 100.')


def _read(session,*,limit,owner=None,pending_only=False):
    _limit(limit)
    statement=select(NotificationOutbox,User.status,UserSubscription.status,
        func.coalesce(UserSettings.notifications_enabled,True),func.coalesce(UserSettings.paused,False)).join(
        StockEvent,StockEvent.id==NotificationOutbox.event_id).join(User,User.id==NotificationOutbox.recipient_id).outerjoin(
        UserSubscription,UserSubscription.id==NotificationOutbox.subscription_id).outerjoin(
        UserSettings,UserSettings.user_id==NotificationOutbox.recipient_id).where(NotificationOutbox.channel=='INTERNAL',
        StockEvent.simulated.is_(True),StockEvent.event_type=='RESTOCK')
    if owner is not None:statement=statement.where(NotificationOutbox.recipient_id==owner)
    if pending_only:statement=statement.where(NotificationOutbox.state=='PENDING')
    rows=session.execute(statement.order_by(NotificationOutbox.created_at.desc(),NotificationOutbox.id.desc()).limit(limit))
    return [PendingWork(row.id,row.event_id,row.recipient_id,row.source_subscription_id,row.product_id,
        row.state,row.created_at,row.channel,row.state=='PENDING' and eligible(account_status,subscription_status,
            notifications_enabled=enabled,paused=paused)) for row,account_status,subscription_status,enabled,paused in rows]


def pending(session,*,limit=20):
    """Bounded saved work, with current suppression evidence; never a send lease."""
    return _read(session,limit=limit,pending_only=True)


def counts(session):
    result={state.value:0 for state in DeliveryState}
    result.update(dict(session.execute(select(NotificationOutbox.state,func.count()).where(
        NotificationOutbox.channel=='INTERNAL').group_by(NotificationOutbox.state)).all()))
    return result


class NotificationReader:
    def __init__(self,auth):self.auth=auth

    def history(self,token,*,limit=20):
        from .schemas import NotificationItem,NotificationsResponse
        with session_scope(build_session_factory(self.auth.engine)) as session:
            principal=self.auth.authenticate_in_session(session,token)
            try:rows=_read(session,limit=limit,owner=principal.account.id)
            except ValueError:raise AuthFailure(422,'Invalid notification limit.') from None
            return NotificationsResponse(items=[NotificationItem.model_validate(row) for row in rows])
