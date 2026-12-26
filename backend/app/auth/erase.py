"""Close an account by erasing the person: everything goes in one transaction, or nothing does.

Products and their price history stay, because they name nobody. The tracker's own rows (watches with targets and PIN
codes, public links, purchases, alerts, choices, Telegram chat, email switch) go with the person through ON DELETE
CASCADE. The older tables are emptied here, because they refuse to lose a person who still has rows in them.
"""
from sqlalchemy import delete, func, or_, select

from ..database.models import (EmailTestAttempt, NotificationDeliveryAttempt, NotificationOutbox, TelegramBinding,
                               TelegramLinkChallenge, User, UserSettings, UserSubscription)
from ..database.old_tables.alerts import TrackingAlertDecision
from ..tracker.models import TrackerUsage
from .account import AccountSecurityService
from .models import AuthRateLimit, AuthSession, PasswordCredential
from .recovery_models import AccountEmailProof, RecoveryChallenge
from .service import AuthFailure, rate_key


def erase(auth, token, data, peer):
    security = AccountSecurityService(auth)
    security._reserve(token, peer)
    with security._scope() as session:
        # This lock comes first here and in the price checks. A message that is being sent holds its own row, so the
        # deletion below waits for it, and no other message can start once this is done.
        owner = auth.authenticate_in_session(session, token, lock=True).account.id
        security._verify(session, owner, data.current_password)
        if session.scalar(select(func.count()).where(TrackingAlertDecision.recipient_id == owner)):
            # Only the old private version on a PC wrote these, and it promised never to delete them.
            raise AuthFailure(409, 'This account has records of the old private version, which cannot be deleted here. Nothing was changed.')
        mine = select(UserSubscription.id).where(UserSubscription.user_id == owner)
        jobs = select(NotificationOutbox.id).where(or_(NotificationOutbox.recipient_id == owner,
                                                       NotificationOutbox.subscription_id.in_(mine)))
        for attempt in (EmailTestAttempt, NotificationDeliveryAttempt):
            session.execute(delete(attempt).where(attempt.outbox_id.in_(jobs)))
        session.execute(delete(NotificationOutbox).where(NotificationOutbox.id.in_(jobs)))
        for table in (UserSubscription, UserSettings, TelegramLinkChallenge, TelegramBinding, AccountEmailProof,
                      RecoveryChallenge, PasswordCredential, AuthSession):
            session.execute(delete(table).where(table.user_id == owner))
        session.execute(delete(User).where(User.id == owner))
        # Last: a message being sent counts itself in this table, and must be able to finish while we wait for it.
        session.execute(delete(TrackerUsage).where(TrackerUsage.name.contains(str(owner))))
        session.execute(delete(AuthRateLimit).where(AuthRateLimit.key_digest.in_(
            [rate_key(action, 'account', str(owner)) for action in ('reauth', 'proof_consume')])))
