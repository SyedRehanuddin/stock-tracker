"""Transactional owner settings; no proof, consent, history or worker mutation."""
from ..auth.service import AuthFailure
from ..database.models import UserSettings
from ..database.session import build_session_factory,session_scope
from ..notifications.coordination import coordinate
from .schemas import MIN_INTERVAL,MAX_INTERVAL,SettingsResponse

SETTING_FIELDS=('paused','notifications_enabled','email_enabled','telegram_enabled',
                'notification_mode','default_check_interval_seconds')


def effective_settings(row):
    if row is None:return SettingsResponse()
    return SettingsResponse(**{key:getattr(row,key) for key in SETTING_FIELDS})


def new_subscription_interval(session,owner):
    value=effective_settings(session.get(UserSettings,owner)).default_check_interval_seconds
    if not MIN_INTERVAL<=value<=MAX_INTERVAL:
        raise AuthFailure(409,'Update your default interval to the supported range before adding a product.')
    return value


class SettingsService:
    def __init__(self,auth):self.auth=auth
    def _scope(self):return session_scope(build_session_factory(self.auth.engine))

    def read(self,token):
        with self._scope() as session:
            owner=self.auth.authenticate_in_session(session,token).account.id
            return effective_settings(session.get(UserSettings,owner))

    def patch(self,token,data):
        with self._scope() as session:
            coordinate(session)
            owner=self.auth.authenticate_in_session(session,token,lock=True).account.id
            row=session.get(UserSettings,owner)
            if row is None:
                row=UserSettings(user_id=owner);session.add(row)
            changes=data.model_fields_set
            for key in SETTING_FIELDS:
                if key in changes:setattr(row,key,getattr(data,key))
            from ..notification_delivery.tracking_work import cancel_owner
            from sqlalchemy import select,func
            now=session.scalar(select(func.clock_timestamp()))
            if row.paused or not row.notifications_enabled:cancel_owner(session,owner,now)
            else:
                if not row.email_enabled:cancel_owner(session,owner,now,'EMAIL')
                if not row.telegram_enabled:cancel_owner(session,owner,now,'TELEGRAM')
            session.flush()
            result=effective_settings(row)
        return result
