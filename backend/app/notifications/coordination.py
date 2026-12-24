"""First-lock boundary for eligibility writers; hold through caller commit/rollback."""
from sqlalchemy import select,text
from ..database.models import User,UserSubscription


def coordinate(session):
    session.execute(text('LOCK TABLE stocktracker.user_settings, stocktracker.user_subscriptions IN SHARE ROW EXCLUSIVE MODE'))


def lock_accounts(session,product_id):
    # Coordination freezes membership, including new owners and absent settings.
    # FOR SHARE blocks status changes but does not impose a users-table write lock.
    owners=select(UserSubscription.user_id).where(UserSubscription.product_id==product_id)
    for _ in session.scalars(select(User.id).where(User.id.in_(owners)).order_by(User.id)
        .with_for_update(read=True).execution_options(yield_per=100)):pass
