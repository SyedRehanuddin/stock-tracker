"""Aggregate-only read-only inspection and a non-destructive retention planner."""
from datetime import timedelta
from sqlalchemy import select,func,and_,or_
from ..database.models import NotificationOutbox,NotificationDeliveryAttempt,EmailTestAttempt,StockCheckAttempt,StockEvent,TelegramBinding,TelegramLinkChallenge
from .service import channel_filter


def ambiguous_work():
    # Count work identities, not ledger rows: new EMAIL outcomes have evidence in
    # both ledgers, while pre-0010 uncertainty has only the historical ledger.
    legacy=select(EmailTestAttempt.id).where(EmailTestAttempt.outbox_id==NotificationOutbox.id,
        EmailTestAttempt.outcome=='TEST_AMBIGUOUS').exists()
    revoked=select(NotificationDeliveryAttempt.id).where(
        NotificationDeliveryAttempt.outbox_id==NotificationOutbox.id,
        NotificationDeliveryAttempt.outcome=='TEST_AUTHORIZATION_REVOKED').exists()
    return or_(NotificationOutbox.terminal_reason=='AMBIGUOUS',legacy,revoked)


def legacy_unknown_failure():
    # Old TELEGRAM failures did not distinguish confirmed failure from ambiguity.
    return and_(NotificationOutbox.channel=='TELEGRAM',NotificationOutbox.state=='FAILED',
        NotificationOutbox.terminal_reason.is_(None))


def inspect_work(service,*,channel=None):
    if channel is not None:channel_filter(channel)
    with service.transaction('inspect') as session:
        now=service.now(session);job=NotificationOutbox
        masks={
            'total':job.id.is_not(None),
            'pending':and_(job.state=='PENDING',job.claim_digest.is_(None)),
            'claimed':and_(job.claim_digest.is_not(None),job.dispatch_started_at.is_(None),job.lease_expires_at>now),
            'dispatch_started':and_(job.claim_digest.is_not(None),job.dispatch_started_at.is_not(None),job.lease_expires_at>now),
            'expired_claims':and_(job.claim_digest.is_not(None),job.lease_expires_at<=now),
            'retry_waiting':and_(job.state=='RETRY',job.claim_digest.is_(None),job.available_at>now),
            'retry_due':and_(job.state=='RETRY',job.claim_digest.is_(None),job.available_at<=now),
            'test_accepted':job.state=='TEST_ACCEPTED',
            'permanent_failures':and_(job.state=='FAILED',job.terminal_reason.in_(['PERMANENT_FAILURE','ATTEMPTS_EXHAUSTED'])),
            'ambiguous_needs_review':ambiguous_work(),
            'legacy_unknown_failure_needs_review':legacy_unknown_failure(),
            'canceled':job.state=='CANCELED',
            'older_than_work_limit':job.created_at<now-timedelta(hours=24),
        }
        statement=select(*[func.count().filter(condition).label(name) for name,condition in masks.items()]).where(
            job.notification_type.in_(['RESTOCK','TARGET_PRICE']),job.channel.in_(['EMAIL','TELEGRAM']))
        if channel is not None:statement=statement.where(job.channel==channel)
        result=dict(session.execute(statement).mappings().one())
        revoked=select(func.count()).select_from(NotificationDeliveryAttempt).where(
            NotificationDeliveryAttempt.outcome=='TEST_AUTHORIZATION_REVOKED')
        if channel is not None:revoked=revoked.where(NotificationDeliveryAttempt.channel==channel)
        result['revoked_after_dispatch_needs_review']=session.scalar(revoked)
        return {'test_only':True,'externally_delivered':0,'counts':result}


def plan_retention(service,*,days=30):
    if type(days) is not int or not 1<=days<=3650:raise ValueError('Retention review age must be 1 to 3650 days.')
    with service.transaction('retention') as session:
        cutoff=service.now(session)-timedelta(days=days)
        count=lambda model,*where:session.scalar(select(func.count()).select_from(model).where(*where))
        return {'test_only':True,'policy':'DRY_RUN_RETAIN_HISTORY','review_age_days':days,'deletions_planned':0,
            'aged_terminal_work_for_policy_review':count(NotificationOutbox,NotificationOutbox.created_at<cutoff,
                NotificationOutbox.state.in_(['TEST_ACCEPTED','FAILED','CANCELED'])),
            'unresolved_ambiguities_retained':count(NotificationOutbox,or_(ambiguous_work(),legacy_unknown_failure())),
            'retained':{
                'shared_observations':count(StockCheckAttempt),'restock_events':count(StockEvent),
                'recipient_snapshots_and_deduplication':count(NotificationOutbox),
                'internal_history':count(NotificationOutbox,NotificationOutbox.channel=='INTERNAL'),
                'classified_attempt_identities':count(NotificationDeliveryAttempt),
                'email_attempt_evidence':count(EmailTestAttempt),
                'telegram_binding_history':count(TelegramBinding),'link_challenge_state':count(TelegramLinkChallenge)},
            'temporary_state_policy':'Only bounded expired-lease recovery clears disposable claim metadata.'}
