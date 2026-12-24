"""Immutable eligibility snapshots; no fan-out, events or delivery."""
from sqlalchemy import select
from ..database.models import Product, User, UserSettings, UserSubscription
from .models import RealCheckBeneficiary as Beneficiary


def lock_graph(session, product_id, extra_users=()):
    """Caller holds coordination first. Same row order as the mock scheduler."""
    owners = set(session.scalars(select(UserSubscription.user_id).where(UserSubscription.product_id == product_id)))
    owners.update(extra_users)
    for _ in session.scalars(select(User.id).where(User.id.in_(owners)).order_by(User.id)
                             .with_for_update().execution_options(yield_per=100)): pass
    for _ in session.scalars(select(UserSettings.user_id).where(UserSettings.user_id.in_(owners))
                             .order_by(UserSettings.user_id).with_for_update().execution_options(yield_per=100)): pass
    session.scalar(select(Product).where(Product.id == product_id).with_for_update())
    for _ in session.scalars(select(UserSubscription.id).where(UserSubscription.product_id == product_id)
                             .order_by(UserSubscription.id).with_for_update().execution_options(yield_per=100)): pass


def capture(session, job, product_id, now):
    from .service import RealCheckJobs
    from ..events.tracking_models import TrackingAlertPreference
    rows = session.execute(select(UserSubscription, UserSettings).join(User, User.id == UserSubscription.user_id)
        .outerjoin(UserSettings, UserSettings.user_id == User.id)
        .where(UserSubscription.product_id == product_id, *RealCheckJobs._eligible(now))
        .order_by(UserSubscription.id).execution_options(yield_per=100))
    for sub, settings in rows:
        preference_revision = session.scalar(select(TrackingAlertPreference.revision).where(
            TrackingAlertPreference.subscription_id == sub.id, TrackingAlertPreference.stream_id == job.stream_id))
        session.add(Beneficiary(job_id=job.id, generation=job.generation, subscription_id=sub.id,
            user_id=sub.user_id, subscription_updated_at=sub.updated_at,
            settings_updated_at=settings.updated_at if settings else None,
            alert_preference_revision=preference_revision))


def current(session, job, product_id, now):
    from .service import RealCheckJobs
    return session.scalars(select(UserSubscription).join(Beneficiary,
        (Beneficiary.subscription_id == UserSubscription.id) & (Beneficiary.user_id == UserSubscription.user_id))
        .join(User, User.id == UserSubscription.user_id)
        .outerjoin(UserSettings, UserSettings.user_id == User.id)
        .where(Beneficiary.job_id == job.id, Beneficiary.generation == job.generation,
               UserSubscription.product_id == product_id,
               UserSubscription.updated_at == Beneficiary.subscription_updated_at,
               UserSettings.updated_at.is_not_distinct_from(Beneficiary.settings_updated_at),
               *RealCheckJobs._eligible(now)).order_by(UserSubscription.id)
        .execution_options(populate_existing=True)).all()
