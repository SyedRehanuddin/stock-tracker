"""Dormant ASA one-shot, sharing the existing ledger and fenced atomic writer."""
from dataclasses import replace
from time import monotonic

from ..providers import ComparisonContext, ErrorCode, ProviderError
from ..providers.amazon.response_diagnostics import ResponseRejection as Rejection
from ..providers.base import utc_now
from ..providers.amazon.asa_native import OfflineASAHTTP, ASAProviderHTTP
from ..providers.amazon.http_policy import require_lease
from ..providers.amazon.mapping import amazon_scraper_result, unknown_result
from ..providers.amazon.transport import decode_response, TransportFailure
from ..quotas.controls import _control
from ..quotas.service import QuotaDenied, QuotaLedger
from .asa_one_shot import PROVIDER, BASELINE, eligible, approved_window, claim_one_shot
from .one_shot_models import ClairOneShotAuthorization as Authorization
from .execution import ExecutionOutcome, _BoundQuota
from .provider_execution import ProviderChecks
from .recurring import RecurringChecks
from .service import RealCheckJobs, JobDenied


class ASAChecks(ProviderChecks):
    @staticmethod
    def _stream(session,identifier,*,lock_product=False):
        return RealCheckJobs._stream(session,identifier,lock_product=lock_product,baselines={PROVIDER:BASELINE})

    def admit(self,stream_id):
        raise JobDenied('EXPLICIT_ASA_ONE_SHOT_REQUIRED')

    def claim_one_shot(self,job_id,*,lease_seconds=90):
        return claim_one_shot(self,job_id,lease_seconds=lease_seconds)

    def _authorized(self,session,job,now,user,settings,subscription):
        auth=session.get(Authorization,job.id)
        try:
            return (auth is not None and job.source_origin==self._source_origin()
                and job.sponsor_id==auth.owner_id and job.subscription_id==auth.subscription_id
                and eligible(session,self,auth,job,now))
        except (QuotaDenied,ValueError):return False

    def pinned_revision(self,claim):
        with self._transaction() as session:
            job=self._guard(session,claim,kind=self.KIND)
            if job is None:raise QuotaDenied('ASA_CLAIM_REVOKED')
            return session.get(Authorization,job.id).approval_revision

    def _valid_debit(self,session,debit,provider):
        return provider==PROVIDER and RecurringChecks._valid_debit(self,session,debit,provider)

    def _validate_completion(self,session,job,now,debit):
        if job.source_origin!=self._source_origin() or not getattr(self,'_completion_verified',False):
            raise JobDenied('NO_BOUND_ASA_COMPLETION')
        control=_control(session,PROVIDER,now,revision=self._approval_revision,lock=True)
        window=approved_window(session,control);auth=session.get(Authorization,job.id)
        if (auth is None or debit.window_id!=window.id or auth.window_id!=window.id
                or auth.approval_revision!=self._approval_revision):raise JobDenied('ASA_APPROVAL_CHANGED')

    def _record_alert_decisions(self,*args):
        pass  # No ASA native alerts, publication, events or delivery authorized.

    def persist(self,claim,result,wire,revision):
        valid=(type(wire) is OfflineASAHTTP and wire.remaining==0 if self._target.name=='test' else
            type(wire) is ASAProviderHTTP and wire.native_attempted and wire.request_id==claim.request_id)
        if not valid:raise JobDenied('WRONG_ASA_EVIDENCE_ORIGIN')
        self._completion_verified=True;self._approval_revision=revision
        try:return RecurringChecks.complete_execution(self,claim,result)
        finally:self._completion_verified=False


class ASABoundQuota(_BoundQuota):
    def __init__(self,jobs,ledger,claim):
        if type(jobs) is not ASAChecks or type(ledger) is not QuotaLedger or jobs._target!=ledger._target:
            raise ValueError('Actual matching ASA job/ledger required')
        super().__init__(jobs,ledger,claim,PROVIDER)
        self.revision=None

    def preflight(self):
        if self.revision is None:self.revision=self.jobs.pinned_revision(self.claim)
        self.revision=self.ledger.provider_preflight(PROVIDER,revision=self.revision)
        return self.revision

    def authorized(self):
        self.ledger.provider_authorized(PROVIDER,self.revision)
        if not self.jobs.execution_authorized(self.claim):raise JobDenied('ASA_CLAIM_REVOKED')

    def begin_dispatch(self,provider,key):
        self._key(provider,key)
        if not self.jobs.record_execution_intent(self.claim):return False
        if self.ledger.begin_provider_dispatch(provider,key,self.revision) is not True:return False
        self.dispatched=self.jobs.execution_authorized(self.claim)
        return self.dispatched


class ASAExecutor:
    def __init__(self,target,credential=None):
        self.jobs=ASAChecks(target);self._ledger=QuotaLedger(target)
        self._wire=ASAProviderHTTP(credential);self._used=False

    @classmethod
    def offline_fixture(cls,target,responses):
        if target.name!='test':raise ValueError('ASA fixtures require guarded test target')
        value=cls(target);value._wire=OfflineASAHTTP(responses)
        return value

    def __enter__(self):return self
    def __exit__(self,*args):
        from ..providers.amazon.asa_native import ASAOperatorCredential
        if type(self._wire._credentials) is ASAOperatorCredential:self._wire._credentials.clear()
        try:self._ledger.__exit__(*args)
        finally:self.jobs.__exit__(*args)

    async def run(self,claim):
        if self._used:return ExecutionOutcome('NOT_DISPATCHED')
        self._used=True
        request=self.jobs.execution_request(claim)
        if request is None:return ExecutionOutcome('NOT_DISPATCHED')
        if (self.jobs._target.name=='test' and type(self._wire) is not OfflineASAHTTP
                or self.jobs._target.name!='test' and type(self._wire) is not ASAProviderHTTP):
            return ExecutionOutcome('NOT_DISPATCHED')
        bound=ASABoundQuota(self.jobs,self._ledger,claim)
        try:bound.preflight();require_lease(claim,self._wire._budget,utc_now())
        except (QuotaDenied,TransportFailure):return ExecutionOutcome('NOT_DISPATCHED')
        started=utc_now();deadline=monotonic()+self._wire._budget.total_seconds
        try:
            raw=await self._wire._perform(request,ledger=bound,claim=claim,deadline=deadline)
            if monotonic()>=deadline:raise TransportFailure(ErrorCode.TIMEOUT,True)
            try:payload=decode_response(raw,limits=self._wire._budget)
            except TransportFailure as error:
                raise TransportFailure(error.code,error.retryable,
                    rejection=Rejection.DEADLINE if error.code==ErrorCode.TIMEOUT else Rejection.JSON_INVALID) from None
            if monotonic()>=deadline:raise TransportFailure(ErrorCode.TIMEOUT,True)
            result=amazon_scraper_result(payload,request.identity,request.context,
                started_at=started,completed_at=utc_now(),received_at=raw.received_at,limits=self._wire._budget)
            result=replace(result,check_completed_at=utc_now())
            if result.error is not None:
                result=replace(result,error=ProviderError(result.error.code,Rejection.PRODUCT_EVIDENCE.value,result.error.retryable))
            if monotonic()>=deadline:raise TransportFailure(ErrorCode.TIMEOUT,True)
        except TransportFailure as error:
            if monotonic()>=deadline:error=TransportFailure(ErrorCode.TIMEOUT,True,rejection=Rejection.DEADLINE)
            result=unknown_result(request,started,utc_now(),error.code,error.retryable,
                rejection=error.rejection or (Rejection.DEADLINE if error.code==ErrorCode.TIMEOUT else Rejection.UNCLASSIFIED))
        if not bound.dispatched:
            self.jobs.defer_execution(claim)
            return ExecutionOutcome('NOT_DISPATCHED')
        result=replace(result,comparison=ComparisonContext(PROVIDER,request.context.tracking,None,BASELINE))
        try:identifier=self.jobs.persist(claim,result,self._wire,bound.revision)
        except QuotaDenied:return ExecutionOutcome('REJECTED')
        return ExecutionOutcome('PERSISTED',identifier) if identifier else ExecutionOutcome('REJECTED')
