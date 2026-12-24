"""Terminal offline eligibility inside fenced completion; no independent replay."""
from sqlalchemy import func, or_, select, update
from sqlalchemy.dialects.postgresql import insert

from ..database.models import ObservationStream, StockCheckAttempt, User, UserSettings
from ..notifications.eligibility import eligible
from ..observations.price_history import EvidenceOrigin, PrivateNativeOrigin, history_scope, project_history
from ..providers import Price
from ..real_checks.beneficiaries import current
from ..real_checks.models import RealCheckBeneficiary, RealCheckJob
from .tracking_models import TrackingAlertDecision, TrackingAlertPreference
from .tracking_policy import AlertEvidence, decide, decide_native


def _evidence(product, stream, row, kind, origin=EvidenceOrigin.OFFLINE_FIXTURE):
    scope = history_scope(product, stream, origin)
    result = project_history(scope, product, stream, [(row, kind)], through_sequence=row.stream_sequence)
    return AlertEvidence(scope, result.points[0]) if result.points else None


def _uninterrupted(session, previous, row, job):
    # Stream sequence alone cannot detect an interleaved different baseline/provider.
    other = session.scalar(select(StockCheckAttempt.id).where(
        StockCheckAttempt.product_id == row.product_id,
        StockCheckAttempt.id.not_in([previous.id, row.id]),
        StockCheckAttempt.check_completed_at >= previous.check_started_at,
        StockCheckAttempt.check_started_at <= row.check_completed_at).limit(1))
    if other is not None:
        return False
    # Also fail closed for an already dispatched other-context request with no
    # final evidence yet. Never refund, settle or recover that job here.
    ambiguous = session.scalar(select(RealCheckJob.id).join(ObservationStream,
        ObservationStream.id == RealCheckJob.stream_id).where(
        ObservationStream.product_id == row.product_id,
        RealCheckJob.stream_id != job.stream_id,
        RealCheckJob.dispatch_intent_at.is_not(None),
        RealCheckJob.dispatch_intent_at <= row.check_completed_at,
        or_(RealCheckJob.finished_at.is_(None), RealCheckJob.finished_at >= previous.check_started_at)).limit(1))
    return ambiguous is None


def record_decisions(session, job, product, stream, row, *, native_beneficiaries=None):
    """Only called before the existing completion transaction commits.

    The caller holds coordination, graph locks, committed debit and live claim
    fencing. No separate evaluation endpoint, retry worker or delayed fan-out.
    """
    native = native_beneficiaries is not None
    expected_kind = 'PROVIDER_EXECUTION' if native else 'OFFLINE_EXECUTION'
    if native and job.source_origin not in {'NATIVE_HTTPS', 'OFFLINE_FIXTURE'}:
        raise ValueError('Unsupported provider decision source')
    origin = (PrivateNativeOrigin.NATIVE_HTTPS if native and job.source_origin == 'NATIVE_HTTPS'
              else EvidenceOrigin.OFFLINE_FIXTURE)
    if (job.kind != expected_kind or job.state != 'INTENT' or row.real_job_id != job.id
            or row.stream_id != job.stream_id or stream.id != job.stream_id):
        raise ValueError('Offline decision must belong to the fenced completion')
    session.flush()
    now = session.scalar(select(func.clock_timestamp()))
    if native:
        from ..real_checks.one_shot import eligible as one_shot_eligible
        from ..real_checks.one_shot_models import ClairOneShotAuthorization as Authorization
        from ..real_checks.provider_execution import ProviderChecks
        authorization = session.get(Authorization, job.id)
        if (authorization is None or authorization.owner_id != job.sponsor_id
                or authorization.subscription_id != job.subscription_id
                or not one_shot_eligible(session, ProviderChecks, authorization, job, now)):
            raise ValueError('Native decision authorization changed before persistence')
    beneficiaries = native_beneficiaries if native else current(session, job, product.id, now)
    preferences = session.scalars(select(TrackingAlertPreference).where(
        TrackingAlertPreference.stream_id == stream.id,
        TrackingAlertPreference.subscription_id.in_([sub.id for sub in beneficiaries]))
        .order_by(TrackingAlertPreference.subscription_id).with_for_update()).all()
    if not preferences:
        return 0
    cohort = 'NATIVE_HTTPS' if origin == PrivateNativeOrigin.NATIVE_HTTPS else 'OFFLINE_EXECUTION'
    after = _evidence(product, stream, row, cohort, origin)
    if after is None:
        raise ValueError('Offline observation provenance is required')
    previous_pair = session.execute(select(StockCheckAttempt, RealCheckJob.kind).outerjoin(
        RealCheckJob, RealCheckJob.id == StockCheckAttempt.real_job_id).where(
        StockCheckAttempt.stream_id == stream.id,
        StockCheckAttempt.stream_sequence == row.stream_sequence - 1)).one_or_none()
    previous = previous_pair[0] if previous_pair is not None else None
    before = None
    if previous is not None and _uninterrupted(session, previous, row, job):
        if native:
            from ..real_checks.one_shot_models import ClairOneShotAuthorization as Authorization
            old_job = session.get(RealCheckJob, previous.real_job_id) if previous.real_job_id else None
            old_auth = session.get(Authorization, previous.real_job_id) if previous.real_job_id else None
            valid = (old_job is not None and old_job.kind == job.kind and old_job.source_origin == job.source_origin
                     and old_auth is not None and old_auth.owner_id == job.sponsor_id
                     and old_auth.subscription_id == job.subscription_id and old_auth.consented_at is not None)
            if valid: before = _evidence(product, stream, previous, cohort, origin)
        else:
            before = _evidence(product, stream, previous, previous_pair[1])
    by_id = {sub.id: sub for sub in beneficiaries}
    inserted = 0
    for preference in preferences:
        subscription = by_id[preference.subscription_id]
        snapshot = session.get(RealCheckBeneficiary, (job.id, job.generation, subscription.id))
        user = session.get(User, subscription.user_id, populate_existing=True)
        settings = session.get(UserSettings, subscription.user_id, populate_existing=True)
        if (snapshot is None or snapshot.alert_preference_revision != preference.revision
                or preference.recipient_id != subscription.user_id or preference.product_id != product.id
                or row.stream_sequence <= preference.baseline_sequence
                or (preference.target_price_inr is None and not preference.restock_enabled)
                or not ((user is not None and user.status == 'ACTIVE' and subscription.status == 'PAUSED'
                    and not (settings and (settings.paused or not settings.notifications_enabled))) if native else
                    eligible(user.status, subscription.status,
                    notifications_enabled=settings.notifications_enabled if settings else True,
                    paused=settings.paused if settings else False))):
            continue
        target = Price(preference.target_price_inr, 'INR', False) if preference.target_price_inr is not None else None
        kind = (decide_native if origin == PrivateNativeOrigin.NATIVE_HTTPS else decide)(before, after, target=target, restock_enabled=preference.restock_enabled,
                      baseline_sequence=preference.baseline_sequence)
        statement = insert(TrackingAlertDecision).values(subscription_id=subscription.id,
            source_subscription_id=subscription.id, recipient_id=subscription.user_id, product_id=product.id,
            stream_id=stream.id, triggering_observation_id=row.id, triggering_sequence=row.stream_sequence,
            previous_observation_id=previous.id if previous is not None else None,
            previous_sequence=previous.stream_sequence if previous is not None else None,
            preference_revision=preference.revision, baseline_sequence=preference.baseline_sequence,
            target_price_inr=preference.target_price_inr, restock_enabled=preference.restock_enabled,
            kind=kind.value, origin=origin.value, delivery_allowed=False, created_at=now,
        ).on_conflict_do_nothing(constraint='uq_tracking_alert_decisions_identity').returning(TrackingAlertDecision.id)
        decision_id=session.scalar(statement)
        if decision_id is not None:
            inserted+=1
            from ..notification_delivery.tracking_work import enqueue
            enqueue(session,decision_id,now)
    return inserted


def detach_subscription(session, subscription_id):
    session.execute(update(TrackingAlertDecision).where(TrackingAlertDecision.subscription_id == subscription_id)
        .values(subscription_id=None))
