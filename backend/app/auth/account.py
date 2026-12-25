"""Owner account security. Credentials and session invalidation commit together."""
from uuid import UUID
from sqlalchemy import delete, func, select, tuple_, update
from ..database.models import (AccountStatus, User, TelegramBinding, TelegramLinkChallenge,
                               Product, NotificationOutbox)
from ..database.session import build_session_factory, session_scope
from ..notifications.coordination import coordinate
from ..notification_delivery.storage import cancel_work
from ..tracker.models import TrackerTelegram
from .models import AuthSession, PasswordCredential
from .schemas import SessionPage, SessionResponse
from .security import hash_password, verify_password
from .service import AuthFailure


class AccountSecurityService:
    def __init__(self, auth):
        self.auth = auth

    def _scope(self):
        return session_scope(build_session_factory(self.auth.engine))

    def sessions(self, token: str, limit: int = 20, cursor: UUID | None = None):
        with self._scope() as session:
            principal = self.auth.authenticate_in_session(session, token)
            query = select(AuthSession).where(AuthSession.user_id == principal.account.id)
            if cursor is not None:
                boundary = session.scalar(query.where(AuthSession.id == cursor))
                if boundary is None:
                    raise AuthFailure(404, 'Session not found.')
                query = query.where(tuple_(AuthSession.created_at, AuthSession.id) <
                                    tuple_(boundary.created_at, boundary.id))
            rows = session.scalars(query.order_by(AuthSession.created_at.desc(), AuthSession.id.desc())
                                   .limit(limit + 1)).all()
            now = session.scalar(select(func.clock_timestamp()))
            items = [SessionResponse(id=r.id, created_at=r.created_at, expires_at=r.expires_at,
                      revoked_at=r.revoked_at, current=r.id == principal.session_id,
                      status='REVOKED' if r.revoked_at else ('EXPIRED' if r.expires_at <= now else 'ACTIVE'))
                     for r in rows[:limit]]
            return SessionPage(items=items, next_cursor=items[-1].id if len(rows) > limit else None)

    def revoke(self, token: str, session_id: UUID):
        with self._scope() as session:
            owner = self.auth.authenticate_in_session(session, token, lock=True).account.id
            target = session.scalar(select(AuthSession).where(AuthSession.id == session_id,
                AuthSession.user_id == owner).with_for_update().execution_options(populate_existing=True))
            if target is None:
                raise AuthFailure(404, 'Session not found.')
            if target.revoked_at is None:
                target.revoked_at = max(target.created_at, session.scalar(select(func.clock_timestamp())))

    def _reserve(self, token, peer):
        # UUID owner bucket, shared across all high-impact operations. Persist even
        # when current-password verification or the subsequent transaction fails.
        principal = self.auth.authenticate(token)
        self.auth.reserve(str(principal.account.id), peer, 'reauth')

    @staticmethod
    def _verify(session, owner, password):
        credential = session.get(PasswordCredential, owner, populate_existing=True)
        if credential is None or not verify_password(credential.password_hash, password.get_secret_value()):
            raise AuthFailure(403, 'Current password is incorrect.')
        return credential

    @staticmethod
    def _revoke_all(session, owner):
        session.execute(update(AuthSession).where(AuthSession.user_id == owner, AuthSession.revoked_at.is_(None))
                        .values(revoked_at=func.greatest(AuthSession.created_at, func.clock_timestamp())))

    def logout_all(self, token, data, peer):
        self._reserve(token, peer)
        with self._scope() as session:
            owner = self.auth.authenticate_in_session(session, token, lock=True).account.id
            self._verify(session, owner, data.current_password)
            self._revoke_all(session, owner)
            # A chat can change products too, so it does not stay connected either.
            session.execute(delete(TrackerTelegram).where(TrackerTelegram.user_id == owner))

    def change_password(self, token, data, peer):
        self._reserve(token, peer)
        encoded = hash_password(data.new_password.get_secret_value())
        with self._scope() as session:
            owner = self.auth.authenticate_in_session(session, token, lock=True).account.id
            credential = self._verify(session, owner, data.current_password)
            if verify_password(credential.password_hash, data.new_password.get_secret_value()):
                raise AuthFailure(409, 'New password must differ from current password.')
            credential.password_hash = encoded
            self._revoke_all(session, owner)

    def deactivate(self, token, data, peer):
        self._reserve(token, peer)
        with self._scope() as session:
            # Same first lock as scheduler, event-time fan-out and test delivery.
            coordinate(session)
            owner = self.auth.authenticate_in_session(session, token, lock=True).account.id
            self._verify(session, owner, data.current_password)
            # Related rows follow the Day 16 graph. The owner lock serializes
            # consent, binding, subscription and other account mutations.
            list(session.scalars(select(TelegramBinding).where(TelegramBinding.user_id == owner)
                                 .order_by(TelegramBinding.id).with_for_update()))
            product_ids = select(NotificationOutbox.product_id).where(NotificationOutbox.recipient_id == owner,
                NotificationOutbox.channel.in_(['EMAIL', 'TELEGRAM']), NotificationOutbox.state.in_(['PENDING', 'RETRY']))
            list(session.scalars(select(Product).where(Product.id.in_(product_ids)).order_by(Product.id).with_for_update()))
            jobs = session.scalars(select(NotificationOutbox).where(NotificationOutbox.recipient_id == owner,
                NotificationOutbox.channel.in_(['EMAIL', 'TELEGRAM']), NotificationOutbox.state.in_(['PENDING', 'RETRY']))
                .order_by(NotificationOutbox.id).with_for_update().execution_options(populate_existing=True)).all()
            now = session.scalar(select(func.clock_timestamp()))
            session.get(User, owner).status = AccountStatus.DISABLED
            self._revoke_all(session, owner)
            for job in jobs:
                cancel_work(session, job, now)
            challenge = session.get(TelegramLinkChallenge, owner)
            if challenge is not None and challenge.state == 'PENDING':
                challenge.state = 'CANCELED'
