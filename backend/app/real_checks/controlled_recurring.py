"""Explicit finite Clair plans; no daemon, activation route or automatic retry."""
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime,timedelta
from uuid import UUID,uuid4
from sqlalchemy import func,select,text
from sqlalchemy.orm import Session
from ..auth.service import AuthFailure
from ..database.models import User,UserSettings,UserSubscription,StockCheckAttempt
from ..database.safety import assert_permissions
from ..database.session import build_engine
from ..notifications.coordination import coordinate
from ..quotas.controls import _control
from ..quotas.service import _target,_active,_balance,_provider_idle,QuotaDenied
from ..quotas.models import ProviderQuotaReservation
from ..quotas.usd import USD_MICROS,EXACT_ACCOUNT,MAX_SINGLE_COST
from ..providers.amazon.transport import HTTPResponse
from ..watchlist.service import WatchlistService,not_found
from .models import RealCheckJob as Job
from .one_shot_models import ClairOneShotAuthorization as Authorization
from .provider_execution import ProviderChecks,ClairProviderExecutor
from .service import LOCK_KEY,JobDenied
from .domain import MAX_GENERATION
from .recurring_models import MonitoringGrant as Grant,MonitoringGrantJob as Link


def test_target(target,purpose):
    if target.name!='test':raise ValueError('Controlled recurring execution requires the guarded test target')
    _target(target,purpose)


@dataclass(frozen=True)
class RecurringApproval:
    owner_id:UUID
    subscription_id:UUID
    stream_id:UUID
    window_id:UUID
    approval_revision:UUID
    evidence_id:UUID
    expires_at:datetime
    max_checks:int
    interval_seconds:int

    def __post_init__(self):
        if (any(not isinstance(getattr(self,k),UUID) for k in ('owner_id','subscription_id','stream_id','window_id','approval_revision','evidence_id'))
                or not isinstance(self.expires_at,datetime) or self.expires_at.utcoffset() is None
                or type(self.max_checks) is not int or not 1<=self.max_checks<=3
                or type(self.interval_seconds) is not int or not 90<=self.interval_seconds<=300):
            raise ValueError('Exact bounded offline operator plan required')


@dataclass(frozen=True)
class NativeRecurringApproval(RecurringApproval):
    """A separate reviewed native pilot, never an offline plan promotion."""


@contextmanager
def operator_session(target,*,native=False):
    (_target if native else test_target)(target,'migration');engine=build_engine(target.settings)
    try:
        with Session(engine,expire_on_commit=False) as session,session.begin():
            assert_permissions(session.connection(),target)
            session.execute(text("SET LOCAL lock_timeout='2s'"));session.execute(text("SET LOCAL statement_timeout='10s'"))
            coordinate(session);session.execute(text('SELECT pg_advisory_xact_lock(:k)'),{'k':LOCK_KEY})
            yield session
    finally:engine.dispose()


def _proof(session,grant,now,*,consent=True,lock=True):
    if grant is None or grant.revoked_at is not None or not grant.approved_at<=now<grant.expires_at:
        raise JobDenied('RECURRING_EXPIRED_OR_REVOKED')
    if consent and grant.consented_at is None:raise JobDenied('RECURRING_OWNER_CONSENT_REQUIRED')
    if grant.provider_id!='clair' or grant.source_origin not in {'OFFLINE_FIXTURE','NATIVE_HTTPS'}:raise JobDenied('CLAIR_GRANT_REQUIRED')
    stream,product=ProviderChecks._stream(session,grant.stream_id)
    if lock:user,settings,sub=ProviderChecks._owner(session,grant.owner_id,grant.subscription_id,product.id)
    else:
        user=session.get(User,grant.owner_id,populate_existing=True)
        settings=session.get(UserSettings,grant.owner_id,populate_existing=True)
        sub=session.scalar(select(UserSubscription).where(UserSubscription.id==grant.subscription_id,
            UserSubscription.user_id==grant.owner_id,UserSubscription.product_id==product.id))
    if (user is None or user.status!='ACTIVE' or sub is None or sub.status!='PAUSED'
            or sub.updated_at!=grant.subscription_updated_at
            or (settings.updated_at if settings else None)!=grant.settings_updated_at or (settings and settings.paused)):
        raise JobDenied('RECURRING_OWNER_STATE_CHANGED')
    control=_control(session,'clair',now,revision=grant.approval_revision,lock=lock)
    window=_active(session,'clair',now)
    if (control.window_id!=grant.window_id or window.id!=grant.window_id
            or window.billing_unit!=USD_MICROS or window.evidence_mode!=EXACT_ACCOUNT
            or window.unit_cost!=grant.unit_cost or not 0<grant.unit_cost<=MAX_SINGLE_COST
            or grant.expires_at>control.expires_at or grant.max_checks*grant.unit_cost>window.cap):
        raise JobDenied('RECURRING_FREE_FUNDING_MISMATCH')
    if grant.source_origin=='NATIVE_HTTPS':
        if (grant.evidence_id!=control.evidence_id or window.cap!=grant.max_checks*grant.unit_cost
                or grant.interval_seconds<max(90,sub.check_interval_seconds)
                or control.approved_at<window.verified_at):
            raise JobDenied('NATIVE_PILOT_SCOPE_CHANGED')
        # The pilot window cannot finance another one-shot or another owner's plan.
        linked=select(Link.job_id).where(Link.grant_id==grant.id)
        if session.scalar(select(Authorization.job_id).where(Authorization.window_id==grant.window_id,
                Authorization.job_id.not_in(linked)).limit(1)) is not None:
            raise JobDenied('NATIVE_WINDOW_SHARED_OR_REUSED')
        if session.scalar(select(ProviderQuotaReservation.id).where(ProviderQuotaReservation.window_id==grant.window_id,
                ProviderQuotaReservation.request_id.not_in(select(Job.request_id).where(Job.id.in_(linked)))).limit(1)) is not None:
            raise JobDenied('NATIVE_WINDOW_SHARED_OR_REUSED')
    return stream,product,sub


def _links(session,grant):
    pairs=session.execute(select(Link,Job).join(Job,Job.id==Link.job_id).where(Link.grant_id==grant.id).order_by(Link.ordinal).limit(4)).all()
    if len(pairs)>grant.max_checks or [p[0].ordinal for p in pairs]!=list(range(1,len(pairs)+1)):
        raise JobDenied('RECURRING_AUDIT_INTEGRITY')
    return pairs


def _initial_native_due(session,grant,now,child=None):
    """A fresh plan cannot shorten the interval after a prior native check."""
    query=select(Job).where(Job.stream_id==grant.stream_id)
    if child is not None:query=query.where(Job.cycle_number<child.cycle_number)
    previous=session.scalar(query.order_by(Job.cycle_number.desc()).limit(1))
    if previous is None:return now
    if previous.state!='COMPLETED' or previous.finished_at is None:
        raise JobDenied('NATIVE_PREVIOUS_ATTEMPT_REQUIRES_REVIEW')
    return previous.finished_at+timedelta(seconds=grant.interval_seconds)


def _previous(session,grant):
    pairs=_links(session,grant)
    if not pairs:return pairs,None
    job=pairs[-1][1]
    if job.state in {'READY','LEASED','INTENT'}:
        if job.state=='READY' and job.generation!=0:raise JobDenied('RECURRING_CRASH_REVIEW_REQUIRED')
        return pairs,job
    if job.state!='COMPLETED':raise JobDenied('RECURRING_PREVIOUS_ATTEMPT_FAILED')
    debit=session.scalar(select(ProviderQuotaReservation).where(ProviderQuotaReservation.provider_id=='clair',ProviderQuotaReservation.request_id==job.request_id))
    row=session.scalar(select(StockCheckAttempt).where(StockCheckAttempt.real_job_id==job.id))
    if (debit is None or debit.state!='CHARGED' or debit.units!=grant.unit_cost or debit.window_id!=grant.window_id
            or row is None or row.availability=='UNKNOWN' or row.observed_at is None):
        raise JobDenied('RECURRING_PREVIOUS_EVIDENCE_UNSAFE')
    return pairs,job


def linked_grant_eligible(session,auth,job,now):
    # Existing one-shot admission validates a transient job before insertion.
    # Such a job cannot have an immutable recurring link yet.
    if job.id is None:return True
    bind=session.get_bind()
    if bind.engine.url.database!='stocktracker_v2_test':
        # Earlier one-shot installations have no recurring tables. No native
        # grant can exist there; preserve their original authorization path.
        if session.scalar(text("SELECT to_regclass('stocktracker.monitoring_grant_jobs')")) is None:return True
    link=session.get(Link,job.id)
    if link is None:return True
    grant=session.get(Grant,link.grant_id)
    try:
        _proof(session,grant,now)
        pairs=_links(session,grant)
        if (grant.source_origin=='NATIVE_HTTPS' and link.ordinal==1
                and _initial_native_due(session,grant,now,job)>now):return False
        return (job.source_origin==grant.source_origin and job.generation<=1
            and not (job.state=='READY' and job.generation!=0)
            and pairs[-1][1].id==job.id and link.ordinal<=grant.max_checks
            and job.stream_id==grant.stream_id and auth.owner_id==grant.owner_id
            and auth.subscription_id==grant.subscription_id and auth.window_id==grant.window_id
            and auth.approval_revision==grant.approval_revision and auth.consented_at==grant.consented_at
            and auth.expires_at==grant.expires_at)
    except (JobDenied,QuotaDenied,ValueError):return False


def approve_recurring(target,approval):
    test_target(target,'migration')
    if type(approval) is not RecurringApproval:raise ValueError('Typed bounded operator approval required')
    with operator_session(target) as session:
        now=ProviderChecks._now(session)
        if not now+timedelta(seconds=90)<approval.expires_at<=now+timedelta(minutes=10):
            raise JobDenied('FINITE_RECURRING_APPROVAL_REQUIRED')
        stream,product=ProviderChecks._stream(session,approval.stream_id,lock_product=True)
        _,settings,sub=ProviderChecks._owner(session,approval.owner_id,approval.subscription_id,product.id)
        if sub is None:raise JobDenied('OWNED_PAUSED_SUBSCRIPTION_REQUIRED')
        window=_active(session,'clair',now)
        grant=Grant(**approval.__dict__,provider_id='clair',source_origin='OFFLINE_FIXTURE',unit_cost=window.unit_cost,approved_at=now,
            subscription_updated_at=sub.updated_at,settings_updated_at=settings.updated_at if settings else None)
        _proof(session,grant,now,consent=False)
        if _balance(session,window).remaining<grant.max_checks*grant.unit_cost:raise QuotaDenied('FREE_QUOTA_EXHAUSTED')
        existing=session.scalar(select(Grant.id).where(Grant.window_id==grant.window_id,Grant.owner_id==grant.owner_id,
            Grant.subscription_id==grant.subscription_id,Grant.stream_id==grant.stream_id).limit(1))
        if existing:raise JobDenied('RECURRING_WINDOW_ALREADY_PLANNED')
        session.add(grant);session.flush();return grant.id


def approve_native_recurring(target,approval):
    """Operator-only finite native authority; never funds or clears a stop.

    Call solely after a separately authorized fresh account/source review.
    TEST callers use fictional evidence, with no production credentials.
    """
    _target(target,'migration')
    if type(approval) is not NativeRecurringApproval:raise ValueError('Distinct native pilot approval required')
    with operator_session(target,native=True) as session:
        now=ProviderChecks._now(session)
        if not now+timedelta(seconds=90)<approval.expires_at<=now+timedelta(minutes=10):
            raise JobDenied('FINITE_RECURRING_APPROVAL_REQUIRED')
        _,product=ProviderChecks._stream(session,approval.stream_id,lock_product=True)
        _,settings,sub=ProviderChecks._owner(session,approval.owner_id,approval.subscription_id,product.id)
        if sub is None:raise JobDenied('OWNED_PAUSED_SUBSCRIPTION_REQUIRED')
        window=_active(session,'clair',now)
        control=_control(session,'clair',now,revision=approval.approval_revision,lock=True)
        if (window.id!=approval.window_id or control.window_id!=window.id
                or window.billing_unit!=USD_MICROS or window.evidence_mode!=EXACT_ACCOUNT
                or control.evidence_id!=approval.evidence_id
                or session.scalar(select(Authorization.job_id).where(Authorization.window_id==window.id).limit(1)) is not None
                or session.scalar(select(ProviderQuotaReservation.id).where(ProviderQuotaReservation.window_id==window.id).limit(1)) is not None
                or session.scalar(select(Grant.id).where(Grant.window_id==window.id).limit(1)) is not None
                or session.scalar(select(Authorization.job_id).where(Authorization.evidence_id==approval.evidence_id).limit(1)) is not None
                or session.scalar(select(Grant.id).where(Grant.evidence_id==approval.evidence_id).limit(1)) is not None):
            raise JobDenied('FRESH_EXCLUSIVE_NATIVE_WINDOW_REQUIRED')
        grant=Grant(**approval.__dict__,provider_id='clair',source_origin='NATIVE_HTTPS',unit_cost=window.unit_cost,
            approved_at=now,subscription_updated_at=sub.updated_at,settings_updated_at=settings.updated_at if settings else None)
        _proof(session,grant,now,consent=False)
        if _balance(session,window).remaining<grant.max_checks*grant.unit_cost:raise QuotaDenied('FREE_QUOTA_EXHAUSTED')
        session.add(grant);session.flush();return grant.id


def state_in_session(session,grant,now,*,read_only=False):
    if grant.revoked_at is not None:return 'REVOKED',None
    if now>=grant.expires_at:return 'EXPIRED',None
    try:
        _proof(session,grant,now,consent=False,lock=not read_only)
        if grant.consented_at is None:return 'CONSENT_REQUIRED',None
        pairs,last=_previous(session,grant)
        if last and last.state in {'READY','LEASED','INTENT'}:
            if last.lease_expires_at is not None and last.lease_expires_at<=now:return 'FAILED',None
            if last.state!='READY':return 'IN_FLIGHT',None
        elif len(pairs)>=grant.max_checks:return 'EXHAUSTED',None
        if _balance(session,_active(session,'clair',now)).remaining<grant.unit_cost:return 'BUDGET_BLOCKED',None
        _provider_idle(session,'clair',now)
        if last and last.state=='READY':
            return ('EXPIRING',None) if now+timedelta(seconds=90)>grant.expires_at else ('READY',None)
        due=(last.finished_at+timedelta(seconds=grant.interval_seconds) if last else
             _initial_native_due(session,grant,now) if grant.source_origin=='NATIVE_HTTPS' else now)
        if max(now,due)+timedelta(seconds=90)>grant.expires_at:return 'EXPIRING',None
        return ('WAITING' if due>now else 'READY'),due
    except QuotaDenied as error:
        return ('RATE_LIMITED' if error.code=='PROVIDER_RATE_LIMIT' else 'BLOCKED'),None
    except (JobDenied,ValueError):return 'FAILED',None


class RecurringConsent:
    def __init__(self,auth):self.auth=auth

    def set(self,token,subscription_id,grant_id,*,enabled,native=False):
        from ..database.config import DatabaseSettings
        from ..database.safety import Target
        url=self.auth.engine.url
        target=Target(DatabaseSettings(url),url.database,url.username,'test' if url.database=='stocktracker_v2_test' else 'dev','application')
        (_target if native else test_target)(target,'application')
        with ProviderChecks(target) as jobs,jobs._transaction() as session:
            owner=self.auth.authenticate_in_session(session,token,lock=True).account.id
            WatchlistService._owned(session,owner,subscription_id)
            grant=session.get(Grant,grant_id)
            origin='NATIVE_HTTPS' if native else 'OFFLINE_FIXTURE'
            if grant is None or grant.owner_id!=owner or grant.subscription_id!=subscription_id or grant.source_origin!=origin:raise not_found()
            now=jobs._now(session)
            if type(enabled) is not bool:raise AuthFailure(422,'Explicit consent choice required.')
            if not enabled:
                if grant.revoked_at is None:grant.revoked_at=now
                for _,job in _links(session,grant):
                    if job.state in {'READY','LEASED','INTENT'}:
                        jobs._terminal(job,'RECONCILE' if job.dispatch_intent_at else 'CANCELED',now)
            else:
                try:_proof(session,grant,now,consent=False)
                except (JobDenied,QuotaDenied,ValueError):raise AuthFailure(409,'Recurring plan expired or changed.') from None
                if grant.consented_at is None:grant.consented_at=now
            session.flush();self.auth.authenticate_in_session(session,token,lock=True)
            return {'grant_id':grant.id,'state':state_in_session(session,grant,now)[0],'live_execution_enabled':False}


class OfflineRecurring:
    ORIGIN='OFFLINE_FIXTURE'
    _validate_target=staticmethod(test_target)

    def __init__(self,target,operator_target):
        self._validate_target(target,'application');self._validate_target(operator_target,'migration')
        a,b=target.settings.url,operator_target.settings.url
        if (a.host,a.port or 5432,a.database)!=(b.host,b.port or 5432,b.database):
            raise ValueError('Matching guarded test instances required')
        self.target=target;self.operator_target=operator_target;self.jobs=ProviderChecks(target)

    def __enter__(self):return self
    def __exit__(self,*args):self.jobs.__exit__(*args)

    def admit(self,grant_id):
        if not isinstance(grant_id,UUID):raise ValueError('Exact grant identity required')
        with operator_session(self.operator_target,native=self.ORIGIN=='NATIVE_HTTPS') as session:
            grant=session.get(Grant,grant_id);now=self.jobs._now(session)
            if grant is None or grant.source_origin!=self.ORIGIN:return None
            state,due=state_in_session(session,grant,now)
            if state!='READY':return None
            pairs,last=_previous(session,grant)
            if last is not None and last.state=='READY':return last.id
            if len(pairs)>=grant.max_checks or due is None or due>now:return None
            if session.scalar(select(Job.id).where(Job.stream_id==grant.stream_id,Job.state.in_(['READY','LEASED','INTENT','RECONCILE','VALIDATED_OFFLINE'])).limit(1)):return None
            previous=session.scalar(select(Job).where(Job.stream_id==grant.stream_id).order_by(Job.cycle_number.desc()).limit(1))
            if previous is not None and (previous.state!='COMPLETED' or previous.cycle_number>=MAX_GENERATION):return None
            job=Job(stream_id=grant.stream_id,request_id=uuid4(),kind='PROVIDER_EXECUTION',source_origin=self.ORIGIN,
                state='READY',cycle_number=1 if previous is None else previous.cycle_number+1,created_at=now)
            session.add(job);session.flush()
            auth=Authorization(job_id=job.id,owner_id=grant.owner_id,subscription_id=grant.subscription_id,
                window_id=grant.window_id,approval_revision=grant.approval_revision,evidence_id=grant.evidence_id,
                approved_at=grant.approved_at,expires_at=grant.expires_at,subscription_updated_at=grant.subscription_updated_at,
                settings_updated_at=grant.settings_updated_at,consented_at=grant.consented_at)
            session.add(auth);session.add(Link(job_id=job.id,grant_id=grant.id,ordinal=len(pairs)+1));session.flush()
            return job.id

    def claim(self,grant_id):
        from .one_shot import claim_in_session
        with self.jobs._transaction() as session:
            grant=session.get(Grant,grant_id);now=self.jobs._now(session)
            if grant is None or grant.source_origin!=self.ORIGIN or state_in_session(session,grant,now)[0]!='READY':return None
            pairs,_=_previous(session,grant)
            if not pairs:return None
            if session.scalar(select(Job.id).where(Job.state.in_(['LEASED','INTENT']),Job.id!=pairs[-1][1].id).limit(1)):return None
            claim=claim_in_session(self.jobs,session,pairs[-1][1].id,lease_seconds=90)
            if claim:
                user=session.get(User,grant.owner_id);turn=session.scalar(select(func.coalesce(func.max(User.real_check_turn),0)))
                if turn>=MAX_GENERATION:raise JobDenied('JOB_COUNTER_REQUIRES_REVIEW')
                user.real_check_turn=turn+1
            return claim

    async def run_once(self,grant_id,response):
        if type(response) is not HTTPResponse:raise ValueError('One immutable synthetic HTTP response required')
        job=self.admit(grant_id)
        claim=self.claim(grant_id) if job else None
        if claim is None:return None
        with ClairProviderExecutor.offline_fixture(self.target,[response]) as executor:
            outcome=await executor.run(claim)
        if outcome.status=='NOT_DISPATCHED':self.jobs.defer_execution(claim)
        return outcome

    def claim_next(self):
        """One bounded fair selection, called explicitly; never a worker loop."""
        with self.jobs._transaction() as session:
            candidates=session.scalars(select(Grant.id).join(User,User.id==Grant.owner_id)
                .where(Grant.source_origin==self.ORIGIN,Grant.revoked_at.is_(None),Grant.consented_at.is_not(None),Grant.expires_at>self.jobs._now(session))
                .order_by(User.real_check_turn,Grant.approved_at,User.id,Grant.id).limit(50)).all()
        for identifier in candidates:
            if self.admit(identifier) is not None:
                claim=self.claim(identifier)
                if claim is not None:return claim
        return None


class NativeRecurring(OfflineRecurring):
    """Dormant supervised native coordinator; no application/worker registers it.

    TEST execution requires one injected immutable response and the existing
    exact-type offline wire. Development never accepts a response injection.
    """
    ORIGIN='NATIVE_HTTPS'

    @staticmethod
    def _validate_target(target,purpose):
        if target.name not in {'dev','test'}:raise ValueError('Dedicated local target required')
        _target(target,purpose)

    async def run_once(self,grant_id,response=None):
        if self.target.name=='test':
            if type(response) is not HTTPResponse:raise ValueError('One synthetic response required for TEST')
        elif response is not None:raise ValueError('Development cannot consume synthetic provider responses')
        job=self.admit(grant_id)
        claim=self.claim(grant_id) if job else None
        if claim is None:return None
        executor=(ClairProviderExecutor.offline_fixture(self.target,[response]) if self.target.name=='test'
                  else ClairProviderExecutor(self.target))
        with executor:outcome=await executor.run(claim)
        if outcome.status=='NOT_DISPATCHED':self.jobs.defer_execution(claim)
        return outcome
