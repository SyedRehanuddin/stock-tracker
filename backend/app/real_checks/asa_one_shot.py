"""ASA finite owner/operator consent policy over the existing retained job tables."""
from datetime import timedelta
from uuid import UUID
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session
from sqlalchemy.exc import SQLAlchemyError

from ..auth.service import AuthFailure
from ..database.models import ObservationStream, StockCheckAttempt
from ..database.safety import assert_permissions
from ..database.session import build_engine
from ..notifications.coordination import coordinate
from ..quotas.controls import _control
from ..quotas.models import ProviderQuotaWindow, ProviderQuotaReservation
from ..quotas.service import _target, QuotaDenied
from ..quotas.asa_snapshot import ASA_FREE_SNAPSHOT
from ..watchlist.service import not_found
from .models import RealCheckJob as Job, RealCheckBeneficiary
from .one_shot import OneShotApproval, _lease_authorized
from .one_shot_models import ClairOneShotAuthorization as Authorization
from .service import JobDenied, LOCK_KEY

PROVIDER = 'amazon-scraper-api'
BASELINE = 'asa-general-provider-receipt-v1'


def expired_asa_predecessor(session, job_id, now, *, pending=False, new_window_id=None):
    """SELECT-only proof of ONE consented, expired, never-claimed ASA attempt.

    READY proof is diagnostic only. Successor admission requires the owner's
    retained CANCELED row. Even RELEASED billing or extra history refuses proof.
    """
    if not isinstance(job_id, UUID):return None
    jobs=session.scalars(select(Job).join(ObservationStream,Job.stream_id==ObservationStream.id)
        .where(ObservationStream.provider_id==PROVIDER).limit(2)).all()
    if len(jobs)!=1 or jobs[0].id!=job_id:return None
    job=jobs[0]
    if (job.state!=('READY' if pending else 'CANCELED') or job.cycle_number!=1
            or job.kind!='PROVIDER_EXECUTION' or job.source_origin not in {'NATIVE_HTTPS','OFFLINE_FIXTURE'}
            or job.generation!=0 or any(getattr(job,k) is not None for k in
                ('claim_digest','claimed_at','lease_expires_at','dispatch_intent_at','sponsor_id',
                 'subscription_id','subscription_updated_at','settings_updated_at'))
            or (pending and job.finished_at is not None)):
        return None
    auth=session.get(Authorization,job.id)
    if (auth is None or auth.consented_at is None or auth.expires_at>now
            or (not pending and (job.finished_at is None or not auth.expires_at<=job.finished_at<=now))):return None
    window=session.get(ProviderQuotaWindow,auth.window_id)
    stream=session.get(ObservationStream,job.stream_id)
    if (window is None or stream is None or stream.provider_id!=PROVIDER
            or stream.baseline_version!=BASELINE or stream.tracking_context!='GENERAL'
            or window.provider_id!=PROVIDER or window.billing_unit!='LEGACY_UNITS'
            or window.evidence_mode!=ASA_FREE_SNAPSHOT or window.cap!=5 or window.unit_cost!=5
            or not (window.entitlement_verified and window.boundary_verified and window.paid_spend_blocked)
            or window.starts_at!=window.verified_at or window.ends_at!=window.verified_until
            or window.ends_at>now or window.ends_at>window.starts_at+timedelta(minutes=5)
            or not window.starts_at<=auth.approved_at<=auth.consented_at<auth.expires_at<=window.verified_until):
        return None
    windows=select(ProviderQuotaWindow.id).where(ProviderQuotaWindow.provider_id==PROVIDER)
    if new_window_id is not None:windows=windows.where(ProviderQuotaWindow.id!=new_window_id)
    if session.scalars(windows.limit(2)).all()!=[window.id]:return None
    if session.scalar(select(ProviderQuotaReservation.id).where(
            (ProviderQuotaReservation.provider_id==PROVIDER) |
            (ProviderQuotaReservation.request_id==job.request_id) |
            (ProviderQuotaReservation.window_id==window.id)).limit(1)) is not None:return None
    if session.scalar(select(StockCheckAttempt.id).where(
            (StockCheckAttempt.provider_id==PROVIDER) |
            (StockCheckAttempt.real_job_id==job.id)).limit(1)) is not None:return None
    if session.scalar(select(RealCheckBeneficiary.job_id).where(RealCheckBeneficiary.job_id==job.id).limit(1)) is not None:return None
    return auth


def approved_window(session, control):
    window=session.get(ProviderQuotaWindow,control.window_id)
    if (window is None or window.provider_id!=PROVIDER or window.billing_unit!='LEGACY_UNITS'
            or window.unit_cost!=5 or window.cap!=5 or window.evidence_mode not in {'EXACT_ACCOUNT',ASA_FREE_SNAPSHOT}):
        raise QuotaDenied('ASA_VERIFIED_FIVE_CREDIT_WINDOW_REQUIRED')
    return window


def eligible(session,jobs,auth,job,now,*,consent=True):
    if (auth is None or job is None or job.kind!='PROVIDER_EXECUTION'
            or not auth.approved_at<=now<auth.expires_at
            or (consent and auth.consented_at is None)):
        return False
    stream,product=jobs._stream(session,job.stream_id)
    user,settings,sub=jobs._owner(session,auth.owner_id,auth.subscription_id,product.id)
    control=_control(session,PROVIDER,now,revision=auth.approval_revision,lock=True)
    window=approved_window(session,control)
    return (auth.window_id==window.id and auth.expires_at<=control.expires_at
        and job.asa_successor_of==window.asa_retained_job_id
        and (window.asa_retained_job_id is None or job.cycle_number==3)
        and stream.tracking_context=='GENERAL' and user is not None and user.status=='ACTIVE'
        and sub is not None and sub.status=='PAUSED' and sub.updated_at==auth.subscription_updated_at
        and (settings.updated_at if settings else None)==auth.settings_updated_at
        and not (settings and settings.paused))


def authorize_asa(target, approval):
    """First ASA attempt or one explicitly reviewed, never-claimed successor."""
    from .asa_execution import ASAChecks
    from .asa_successor import ASARetainedDebitApproval,retained_asa_debit
    _target(target,'migration')
    if type(approval) not in {OneShotApproval,ASARetainedDebitApproval} or approval.consented_abandonment is not None:
        raise ValueError('Exact fresh ASA one-shot approval required')
    engine=build_engine(target.settings)
    try:
        with Session(engine) as session,session.begin():
            assert_permissions(session.connection(),target)
            session.execute(text("SET LOCAL lock_timeout='2s'"))
            session.execute(text("SET LOCAL statement_timeout='10s'"))
            coordinate(session);session.execute(text('SELECT pg_advisory_xact_lock(:k)'),{'k':LOCK_KEY})
            now=session.scalar(select(func.clock_timestamp()))
            if not now<approval.expires_at<=now+timedelta(minutes=10):raise JobDenied('FINITE_ASA_APPROVAL_REQUIRED')
            previous=None
            retained=None
            prior=session.scalar(select(Job.id).join(ObservationStream,Job.stream_id==ObservationStream.id)
                .where(ObservationStream.provider_id==PROVIDER).limit(1))
            if type(approval) is ASARetainedDebitApproval:
                window=session.get(ProviderQuotaWindow,approval.window_id)
                retained=(retained_asa_debit(session,approval.retained_job_id,window.asa_retained_debit_id,
                    now,new_window_id=window.id) if window and window.asa_retained_job_id==approval.retained_job_id else None)
                if retained is None:raise JobDenied('ASA_RETAINED_DEBIT_REVIEW_REQUIRED')
            elif approval.canceled_predecessor_id is not None:
                previous=expired_asa_predecessor(session,approval.canceled_predecessor_id,now,
                    new_window_id=approval.window_id)
                if previous is None:raise JobDenied('ASA_NEVER_CLAIMED_PREDECESSOR_REQUIRED')
            elif prior is not None:raise JobDenied('ASA_PRIOR_JOB_REQUIRES_REVIEW')
            prior_debits=select(ProviderQuotaReservation.id).where(ProviderQuotaReservation.provider_id==PROVIDER)
            if retained is not None:prior_debits=prior_debits.where(ProviderQuotaReservation.id!=retained.id)
            if session.scalar(prior_debits.limit(1)) is not None:
                raise JobDenied('ASA_PRIOR_BILLING_REQUIRES_REVIEW')
            stream,product=ASAChecks._stream(session,approval.stream_id,lock_product=True)
            user,settings,sub=ASAChecks._owner(session,approval.owner_id,approval.subscription_id,product.id)
            if sub is None:raise JobDenied('OWNED_PAUSED_SUBSCRIPTION_REQUIRED')
            if retained is not None:
                old=session.get(Job,approval.retained_job_id);old_auth=session.get(Authorization,old.id)
                history=session.scalars(select(Authorization).join(Job,Authorization.job_id==Job.id)
                    .where(Job.stream_id==old.stream_id)).all()
                evidence={v.evidence_id for v in history}|set(session.scalars(select(ProviderQuotaWindow.evidence_id)
                    .where(ProviderQuotaWindow.provider_id==PROVIDER,ProviderQuotaWindow.id!=approval.window_id)).all())
                if (old.stream_id!=stream.id or old.source_origin!=('OFFLINE_FIXTURE' if target.name=='test' else 'NATIVE_HTTPS')
                        or old_auth.owner_id!=approval.owner_id or old_auth.subscription_id!=approval.subscription_id
                        or sub.updated_at!=old_auth.subscription_updated_at
                        or (settings.updated_at if settings else None)!=old_auth.settings_updated_at
                        or approval.evidence_id in evidence or window.evidence_id in evidence
                        or approval.approval_revision in {v.approval_revision for v in history}
                        or approval.request_id in session.scalars(select(Job.request_id).where(Job.stream_id==old.stream_id)).all()):
                    raise JobDenied('ASA_FRESH_RETAINED_SUCCESSOR_REQUIRED')
            if previous is not None:
                old=session.get(Job,previous.job_id);old_window=session.get(ProviderQuotaWindow,previous.window_id)
                window=session.get(ProviderQuotaWindow,approval.window_id)
                if (old.stream_id!=stream.id or old.source_origin!=('OFFLINE_FIXTURE' if target.name=='test' else 'NATIVE_HTTPS')
                        or previous.owner_id!=approval.owner_id or previous.subscription_id!=approval.subscription_id
                        or sub.updated_at!=previous.subscription_updated_at
                        or (settings.updated_at if settings else None)!=previous.settings_updated_at
                        or approval.request_id==old.request_id or approval.window_id==old_window.id
                        or approval.evidence_id in {previous.evidence_id,old_window.evidence_id}
                        or approval.approval_revision==previous.approval_revision
                        or window is None or window.evidence_mode!=ASA_FREE_SNAPSHOT
                        or window.starts_at<old.finished_at or window.verified_at<old.finished_at
                        or window.evidence_id in {previous.evidence_id,old_window.evidence_id}):
                    raise JobDenied('ASA_FRESH_MATCHING_SUCCESSOR_REQUIRED')
            job=Job(stream_id=stream.id,request_id=approval.request_id,kind='PROVIDER_EXECUTION',
                source_origin='OFFLINE_FIXTURE' if target.name=='test' else 'NATIVE_HTTPS',
                state='READY',cycle_number=3 if retained else (2 if previous else 1),created_at=now,
                asa_successor_of=approval.retained_job_id if retained else None)
            auth=Authorization(owner_id=approval.owner_id,subscription_id=approval.subscription_id,
                window_id=approval.window_id,approval_revision=approval.approval_revision,
                evidence_id=approval.evidence_id,approved_at=now,expires_at=approval.expires_at,
                subscription_updated_at=sub.updated_at,settings_updated_at=settings.updated_at if settings else None)
            if not eligible(session,ASAChecks,auth,job,now,consent=False):
                raise JobDenied('OWNED_PAUSED_SUBSCRIPTION_REQUIRED')
            if session.scalar(select(Authorization.job_id).where(Authorization.window_id==auth.window_id).limit(1)) is not None:
                raise JobDenied('ASA_WINDOW_ALREADY_BOUND')
            session.add(job);session.flush();auth.job_id=job.id;session.add(auth);session.flush()
            identifier=job.id
        return identifier
    except SQLAlchemyError:raise JobDenied('ASA_AUTHORIZATION_DATABASE_UNAVAILABLE') from None
    finally:engine.dispose()


class ASAConsent:
    def __init__(self, auth):self.auth=auth

    def set(self,token,subscription_id,job_id,*,enabled=True):
        from ..database.config import DatabaseSettings
        from ..database.safety import Target
        from .asa_execution import ASAChecks
        url=self.auth.engine.url
        target=Target(DatabaseSettings(url),url.database,url.username,
            'test' if url.database=='stocktracker_v2_test' else 'dev','application')
        with ASAChecks(target) as jobs,jobs._transaction() as session:
            owner=self.auth.authenticate_in_session(session,token,lock=True).account.id
            auth=session.get(Authorization,job_id);job=session.get(Job,job_id)
            if (auth is None or auth.owner_id!=owner or auth.subscription_id!=subscription_id
                    or job is None or session.get(ObservationStream,job.stream_id).provider_id!=PROVIDER):
                raise not_found()
            if not enabled:
                if job.state in {'READY','LEASED','INTENT'}:
                    jobs._terminal(job,'RECONCILE' if job.dispatch_intent_at else 'CANCELED',jobs._now(session))
                return {'job_id':job.id,'state':job.state,'monitoring':'PAUSED','dispatch_performed_by_this_operation':False}
            try:valid=eligible(session,jobs,auth,job,jobs._now(session),consent=False)
            except (QuotaDenied,ValueError):valid=False
            if not valid or job.state!='READY' or job.generation!=0:
                raise AuthFailure(409,'ASA authorization expired or changed.')
            if auth.consented_at is None:auth.consented_at=jobs._now(session)
            return {'job_id':job.id,'state':'CONSENTED','monitoring':'PAUSED','dispatch_performed_by_this_operation':False}


def claim_one_shot(jobs,job_id,*,lease_seconds=90):
    if type(lease_seconds) is not int or not 75<=lease_seconds<=120:raise ValueError('Bounded ASA lease required')
    with jobs._transaction() as session:
        auth=session.get(Authorization,job_id);job=session.get(Job,job_id);now=jobs._now(session)
        if (auth is None or job is None or job.state!='READY' or job.generation!=0
                or job.source_origin!=jobs._source_origin()):return None
        try:valid=eligible(session,jobs,auth,job,now)
        except (QuotaDenied,ValueError):valid=False
        if not valid or now+timedelta(seconds=lease_seconds)>auth.expires_at:return None
        if session.scalar(select(ProviderQuotaReservation.id).where(
                ProviderQuotaReservation.provider_id==PROVIDER,ProviderQuotaReservation.request_id==job.request_id)) is not None:return None
        if session.scalar(select(RealCheckBeneficiary.job_id).where(RealCheckBeneficiary.job_id==job.id)) is not None:return None
        return _lease_authorized(session,jobs,auth,job,now,lease_seconds)
