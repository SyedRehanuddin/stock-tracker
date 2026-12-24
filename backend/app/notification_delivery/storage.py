"""Session-owned atomic evidence/outcome updates; never executes a sink."""
from ..database.models import NotificationDeliveryAttempt
from .contracts import Outcome,next_state


def clear_lease(job):
    job.claim_digest=None;job.claimed_at=None;job.lease_expires_at=None
    job.dispatch_started_at=None;job.active_attempt_id=None


def finalize(session,job,outcome,now):
    if job.active_attempt_id is None or job.dispatch_started_at is None:
        raise ValueError('A durable dispatch start is required.')
    # Cancellation must remain possible after a backward wall-clock adjustment.
    now=max(now,job.dispatch_started_at)
    session.add(NotificationDeliveryAttempt(id=job.active_attempt_id,outbox_id=job.id,channel=job.channel,notification_type=job.notification_type,
        attempt_number=job.attempt_count,generation=job.lease_generation,claim_digest=job.claim_digest,
        attempted_at=job.dispatch_started_at,completed_at=now,outcome='TEST_'+outcome.value,simulated=True))
    if job.channel=='EMAIL' and job.tracking_decision_id is None:
        # Preserve the existing immutable email ledger and its injection/review boundary.
        from ..email_delivery.processor import record_attempt
        legacy=Outcome.AMBIGUOUS if outcome==Outcome.AUTHORIZATION_REVOKED else outcome
        record_attempt(session,job,job.attempt_count,job.dispatch_started_at,legacy)
    state,due,reason=next_state(job.channel,outcome,job.attempt_count,now)
    job.state=state;job.available_at=due;job.terminal_reason=reason
    clear_lease(job);session.flush()
    return state


def cancel_work(session,job,now):
    if job.state in {'TEST_ACCEPTED','FAILED','CANCELED'}:return
    if job.dispatch_started_at is not None:
        finalize(session,job,Outcome.AUTHORIZATION_REVOKED,now)
    else:
        clear_lease(job);job.state='CANCELED';job.terminal_reason='AUTHORIZATION_REVOKED'
