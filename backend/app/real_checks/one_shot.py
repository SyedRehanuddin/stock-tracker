"""Explicit operator authorization then owner consent. Never send HTTP here."""
from dataclasses import dataclass
from datetime import datetime, timedelta
import hashlib
import secrets
from uuid import UUID

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session
from sqlalchemy.exc import SQLAlchemyError
from ..auth.service import AuthFailure
from ..database.models import UserSubscription,ObservationStream,StockCheckAttempt
from ..database.safety import assert_permissions
from ..database.session import build_engine
from ..notifications.coordination import coordinate
from ..quotas.controls import _control
from ..quotas.service import _target, QuotaDenied
from ..quotas.models import ProviderQuotaWindow,ProviderQuotaReservation
from ..quotas.usd import USD_MICROS, FREE_SINGLE_ESTIMATE
from ..watchlist.service import not_found
from .domain import Claim
from .models import RealCheckJob as Job, RealCheckBeneficiary
from .one_shot_models import ClairOneShotAuthorization as Authorization
from .service import JobDenied, LOCK_KEY


@dataclass(frozen=True)
class ConsentedAbandonmentReview:
    """Explicit ordered review of two retained jobs, never a general retry."""
    first_job_id: UUID
    consented_job_id: UUID

    def __post_init__(self):
        if (not isinstance(self.first_job_id,UUID) or not isinstance(self.consented_job_id,UUID)
                or self.first_job_id==self.consented_job_id):
            raise ValueError('Distinct typed predecessor identities required')


@dataclass(frozen=True)
class OneShotApproval:
    owner_id: UUID
    subscription_id: UUID
    stream_id: UUID
    request_id: UUID
    window_id: UUID
    approval_revision: UUID
    evidence_id: UUID
    expires_at: datetime
    canceled_predecessor_id: UUID | None = None
    consented_abandonment: ConsentedAbandonmentReview | None = None

    def __post_init__(self):
        if (any(not isinstance(getattr(self,k),UUID) for k in
                ('owner_id','subscription_id','stream_id','request_id','window_id','approval_revision','evidence_id'))
                or not isinstance(self.expires_at,datetime) or self.expires_at.utcoffset() is None
                or (self.canceled_predecessor_id is not None and not isinstance(self.canceled_predecessor_id,UUID))
                or (self.consented_abandonment is not None and
                    (type(self.consented_abandonment) is not ConsentedAbandonmentReview
                     or self.canceled_predecessor_id is not None))):
            raise ValueError('Exact finite operator authorization required')


def expired_unsent_authorization(session,job,now,*,state='CANCELED'):
    """Read-only proof, not a cancellation, approval, retry or billing refund.

    Only the unconsented, never-claimed estimated-Free case qualifies. Existing
    owner cancellation retains the old authorization/window and finished time.
    Even RELEASED reservations or old beneficiary rows make proof fail closed.
    """
    return _expired_never_claimed(session,job,now,state=state,consented=False)


def _expired_never_claimed(session,job,now,*,state,consented):
    if (job is None or state not in {'READY','CANCELED'} or job.state!=state
            or job.kind!='PROVIDER_EXECUTION' or job.source_origin not in {'NATIVE_HTTPS','OFFLINE_FIXTURE'}
            or job.generation!=0 or any(getattr(job,k) is not None for k in
                ('claim_digest','claimed_at','lease_expires_at','dispatch_intent_at','sponsor_id',
                 'subscription_id','subscription_updated_at','settings_updated_at'))
            or (state=='READY' and job.finished_at is not None)
            or (state=='CANCELED' and job.finished_at is None)):
        return None
    auth=session.get(Authorization,job.id)
    if auth is None or (auth.consented_at is not None)!=consented or auth.expires_at>now:return None
    if consented and state=='CANCELED' and job.finished_at<auth.consented_at:return None
    window=session.get(ProviderQuotaWindow,auth.window_id)
    stream=session.get(ObservationStream,job.stream_id)
    if (window is None or stream is None or stream.provider_id!='clair'
            or stream.baseline_version!='clair-pin-provider-receipt-v1'
            or window.provider_id!='clair' or window.billing_unit!=USD_MICROS
            or window.evidence_mode!=FREE_SINGLE_ESTIMATE or window.cap!=window.unit_cost
            or not 0<window.unit_cost<=11500 or window.verified_until>now
            or not window.starts_at<=auth.approved_at<auth.expires_at<=window.verified_until):
        return None
    if session.scalar(select(ProviderQuotaReservation.id).where(
            (ProviderQuotaReservation.request_id==job.request_id) |
            (ProviderQuotaReservation.window_id==window.id)).limit(1)) is not None:return None
    if session.scalar(select(StockCheckAttempt.id).where(StockCheckAttempt.real_job_id==job.id).limit(1)) is not None:return None
    if session.scalar(select(RealCheckBeneficiary.job_id).where(RealCheckBeneficiary.job_id==job.id).limit(1)) is not None:return None
    return auth


def consented_abandonment_chain(session,review,now,*,pending=False,new_window_id=None):
    """SELECT-only proof of exactly two reviewed Clair jobs and their windows.

    READY second-job proof is diagnostic only. Admission requires authenticated
    cancellation, preserving consent, and a distinct fresh operator window.
    Global billing/evidence ambiguity or any extra history fails closed.
    """
    if type(review) is not ConsentedAbandonmentReview:return None
    jobs=session.scalars(select(Job).join(ObservationStream,Job.stream_id==ObservationStream.id)
        .where(ObservationStream.provider_id=='clair').order_by(Job.cycle_number,Job.id).limit(3)).all()
    if (len(jobs)!=2 or [j.id for j in jobs]!=[review.first_job_id,review.consented_job_id]
            or [j.cycle_number for j in jobs]!=[1,2] or jobs[0].stream_id!=jobs[1].stream_id
            or jobs[0].source_origin!=jobs[1].source_origin):return None
    first=expired_unsent_authorization(session,jobs[0],now)
    second=_expired_never_claimed(session,jobs[1],now,state='READY' if pending else 'CANCELED',consented=True)
    if (first is None or second is None or first.owner_id!=second.owner_id
            or first.subscription_id!=second.subscription_id or first.window_id==second.window_id
            or jobs[0].finished_at>second.approved_at):return None
    windows=select(ProviderQuotaWindow).where(ProviderQuotaWindow.provider_id=='clair')
    if new_window_id is not None:windows=windows.where(ProviderQuotaWindow.id!=new_window_id)
    windows=session.scalars(windows.limit(3)).all()
    if len(windows)!=2 or {w.id for w in windows}!={first.window_id,second.window_id}:return None
    if any(not (w.entitlement_verified and w.boundary_verified and w.paid_spend_blocked) for w in windows):return None
    second_window=next(w for w in windows if w.id==second.window_id)
    if second_window.verified_at<jobs[0].finished_at or second_window.starts_at<jobs[0].finished_at:return None
    if session.scalar(select(ProviderQuotaReservation.id).where(ProviderQuotaReservation.provider_id=='clair').limit(1)) is not None:return None
    if session.scalar(select(StockCheckAttempt.id).where(StockCheckAttempt.provider_id=='clair').limit(1)) is not None:return None
    return (first,second)


def eligible(session, jobs, auth, job, now, *, consent=True):
    """Revalidate the exact PAUSED owner snapshot, approval and immutable stream."""
    if auth is None or not auth.approved_at <= now < auth.expires_at:
        return False
    if consent and auth.consented_at is None:
        return False
    # An offline recurring plan can only narrow the existing one-shot gates.
    # Native jobs and legacy one-shot authorizations keep their original path.
    from .controlled_recurring import linked_grant_eligible
    if not linked_grant_eligible(session,auth,job,now):return False
    stream, product = jobs._stream(session,job.stream_id)
    user, settings, sub = jobs._owner(session,auth.owner_id,auth.subscription_id,product.id)
    control = _control(session,'clair',now,revision=auth.approval_revision,lock=True)
    window = session.get(ProviderQuotaWindow,auth.window_id)
    return (job.kind == 'PROVIDER_EXECUTION' and stream.provider_id == 'clair'
        and control.window_id == auth.window_id and window.billing_unit == USD_MICROS
        and auth.expires_at <= control.expires_at and user is not None and user.status == 'ACTIVE'
        and sub is not None and sub.status == 'PAUSED'
        and sub.updated_at == auth.subscription_updated_at
        and (settings.updated_at if settings else None) == auth.settings_updated_at
        and not (settings and settings.paused))


def authorize_one_shot(target, approval, *, _recurring_cycle=False):
    """Migration-role operator action after external review; tests use test evidence.

    Creates no window/approval, debit, observation or consent. Request UUID is
    unique and never reused, even for expired/canceled work. No automatic retry.
    """
    from .provider_execution import ProviderChecks
    _target(target,'migration')
    if _recurring_cycle and target.name != 'test':
        raise ValueError('Recurring cycles remain test-only')
    if type(approval) is not OneShotApproval: raise ValueError('Typed one-shot approval required')
    engine=build_engine(target.settings)
    try:
        with Session(engine,expire_on_commit=False) as session, session.begin():
            assert_permissions(session.connection(),target)
            session.execute(text("SET LOCAL lock_timeout='2s'"))
            session.execute(text("SET LOCAL statement_timeout='10s'"))
            coordinate(session);session.execute(text('SELECT pg_advisory_xact_lock(:k)'),{'k':LOCK_KEY})
            now=session.scalar(select(func.clock_timestamp()))
            if not now < approval.expires_at <= now+timedelta(minutes=10):
                raise JobDenied('FINITE_ONE_SHOT_REQUIRED')
            stream, product=ProviderChecks._stream(session,approval.stream_id,lock_product=True)
            user, settings, sub=ProviderChecks._owner(session,approval.owner_id,approval.subscription_id,product.id)
            if sub is None: raise JobDenied('OWNED_PAUSED_SUBSCRIPTION_REQUIRED')
            # Default policy is unchanged. A reviewed new attempt may explicitly
            # follow only an expired, unconsented, never-claimed cancellation.
            last=session.scalar(select(Job).where(Job.stream_id==stream.id).order_by(Job.cycle_number.desc()).limit(1))
            if approval.consented_abandonment is not None:
                previous=consented_abandonment_chain(session,approval.consented_abandonment,now,
                    new_window_id=approval.window_id)
                window=session.get(ProviderQuotaWindow,approval.window_id)
                if previous is None:raise JobDenied('CONSENTED_ABANDONMENT_NOT_PROVEN')
                evidence={a.evidence_id for a in previous}|{session.get(ProviderQuotaWindow,a.window_id).evidence_id for a in previous}
                requests={session.get(Job,a.job_id).request_id for a in previous}
                if (last is None or last.id!=approval.consented_abandonment.consented_job_id
                        or any(a.owner_id!=approval.owner_id or a.subscription_id!=approval.subscription_id for a in previous)
                        or approval.request_id in requests or approval.window_id in {a.window_id for a in previous}
                        or approval.evidence_id in evidence or window is None or window.evidence_id in evidence
                        or window.evidence_mode!=FREE_SINGLE_ESTIMATE or window.verified_at<last.finished_at
                        or window.starts_at<last.finished_at):
                    raise JobDenied('CONSENTED_ABANDONMENT_BINDING_MISMATCH')
            elif last is not None and last.state != 'COMPLETED':
                previous=expired_unsent_authorization(session,last,now)
                window=session.get(ProviderQuotaWindow,approval.window_id)
                prior_count=session.scalar(select(func.count()).select_from(Job).join(ObservationStream,Job.stream_id==ObservationStream.id)
                    .where(ObservationStream.provider_id=='clair'))
                if (previous is None or last.cycle_number!=1 or prior_count!=1 or approval.canceled_predecessor_id!=last.id
                        or previous.owner_id!=approval.owner_id or previous.subscription_id!=approval.subscription_id
                        or approval.request_id==last.request_id or approval.window_id==previous.window_id
                        or window is None or window.evidence_mode!=FREE_SINGLE_ESTIMATE
                        or window.verified_at<last.finished_at or window.starts_at<last.finished_at
                        or approval.evidence_id in {previous.evidence_id,session.get(ProviderQuotaWindow,previous.window_id).evidence_id}
                        or window.evidence_id in {previous.evidence_id,session.get(ProviderQuotaWindow,previous.window_id).evidence_id}):
                    raise JobDenied('UNRESOLVED_ONE_SHOT_PREDECESSOR')
            elif approval.canceled_predecessor_id is not None:
                raise JobDenied('CANCELED_PREDECESSOR_REVIEW_MISMATCH')
            if _recurring_cycle and last is not None and now < last.finished_at + timedelta(seconds=max(90, sub.check_interval_seconds)):
                raise JobDenied('CYCLE_NOT_DUE_OR_RECONCILIATION_REQUIRED')
            job=Job(stream_id=stream.id,request_id=approval.request_id,kind='PROVIDER_EXECUTION',
                source_origin='OFFLINE_FIXTURE' if target.name=='test' else 'NATIVE_HTTPS',
                state='READY',cycle_number=1 if last is None else last.cycle_number+1,created_at=now)
            auth=Authorization(owner_id=approval.owner_id,subscription_id=approval.subscription_id,
                window_id=approval.window_id,approval_revision=approval.approval_revision,
                evidence_id=approval.evidence_id,approved_at=now,expires_at=approval.expires_at,
                subscription_updated_at=sub.updated_at,settings_updated_at=settings.updated_at if settings else None)
            # ProviderChecks methods use no engine when operating in this transaction.
            if not eligible(session,ProviderChecks,auth,job,now,consent=False):
                raise JobDenied('OWNED_PAUSED_SUBSCRIPTION_REQUIRED')
            window=session.get(ProviderQuotaWindow,approval.window_id)
            if (window.evidence_mode == FREE_SINGLE_ESTIMATE and session.scalar(select(Authorization.job_id)
                    .where(Authorization.window_id==window.id).limit(1)) is not None):
                raise JobDenied('SINGLE_REQUEST_ALREADY_AUTHORIZED')
            session.add(job); session.flush();auth.job_id=job.id;session.add(auth);session.flush()
            identifier=job.id
        return identifier
    except SQLAlchemyError:
        raise JobDenied('ONE_SHOT_DATABASE_UNAVAILABLE') from None
    finally: engine.dispose()


class OneShotConsent:
    def __init__(self,auth): self.auth=auth

    def set(self,token,subscription_id,job_id,*,enabled=True):
        from ..database.config import DatabaseSettings
        from ..database.safety import Target
        from .provider_execution import ProviderChecks
        url=self.auth.engine.url
        target=Target(DatabaseSettings(url),url.database,url.username,
            'test' if url.database=='stocktracker_v2_test' else 'dev','application')
        with ProviderChecks(target) as jobs, jobs._transaction() as session:
            owner=self.auth.authenticate_in_session(session,token,lock=True).account.id
            auth=session.get(Authorization,job_id)
            if auth is None or auth.owner_id != owner or auth.subscription_id != subscription_id: raise not_found()
            job=session.get(Job,job_id)
            now=jobs._now(session)
            if not enabled:
                if job.state in {'READY','LEASED','INTENT'}:
                    jobs._terminal(job,'RECONCILE' if job.dispatch_intent_at else 'CANCELED',now)
                return {'job_id':job.id,'state':job.state,'monitoring':'PAUSED','dispatch_performed_by_this_operation':False}
            try: valid=eligible(session,jobs,auth,job,now,consent=False)
            except (QuotaDenied,ValueError): valid=False
            if not valid or job.state != 'READY': raise AuthFailure(409,'One-shot authorization expired or changed.')
            # Repeated identical consent is idempotent, never a new attempt.
            if auth.consented_at is None: auth.consented_at=now
            return {'job_id':job.id,'state':'CONSENTED','monitoring':'PAUSED','dispatch_performed_by_this_operation':False}


def claim_one_shot(jobs,job_id,*,lease_seconds=90):
    if type(lease_seconds) is not int or not 75 <= lease_seconds <= 120:
        raise ValueError('Sufficient bounded one-shot lease required')
    with jobs._transaction() as session:
        return claim_in_session(jobs, session, job_id, lease_seconds=lease_seconds)


def claim_in_session(jobs, session, job_id, *, lease_seconds):
    auth=session.get(Authorization,job_id)
    job=session.get(Job,job_id)
    now=jobs._now(session)
    if auth is None or job is None or job.state!='READY': return None
    if not eligible(session,jobs,auth,job,now) or now+timedelta(seconds=lease_seconds)>auth.expires_at: return None
    return _lease_authorized(session, jobs, auth, job, now, lease_seconds)


def _lease_authorized(session, jobs, auth, job, now, lease_seconds):
    """Shared mechanics only; caller must prove its provider-specific eligibility."""
    token=secrets.token_urlsafe(32)
    job.state='LEASED';job.generation+=1;job.claim_digest=hashlib.sha256(token.encode('ascii')).hexdigest()
    job.claimed_at=now;job.lease_expires_at=now+timedelta(seconds=lease_seconds)
    job.sponsor_id=auth.owner_id;job.subscription_id=auth.subscription_id
    job.subscription_updated_at=auth.subscription_updated_at;job.settings_updated_at=auth.settings_updated_at
    from ..events.tracking_models import TrackingAlertPreference
    preference = session.get(TrackingAlertPreference, (auth.subscription_id, job.stream_id))
    session.add(RealCheckBeneficiary(job_id=job.id,generation=job.generation,
        subscription_id=auth.subscription_id,user_id=auth.owner_id,
        subscription_updated_at=auth.subscription_updated_at,settings_updated_at=auth.settings_updated_at,
        alert_preference_revision=preference.revision if preference else None))
    session.flush()
    result=Claim(job.id,job.stream_id,job.request_id,job.generation,token,job.lease_expires_at)
    return result
