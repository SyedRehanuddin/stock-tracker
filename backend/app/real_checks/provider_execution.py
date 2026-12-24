"""Explicit Clair one-shot execution; no live worker/API or automatic admission.

Existing fair claims, quota, leases and atomic persistence are reused. Test jobs
always retain fixture provenance. Genuine jobs cannot use fixture transports;
neither cohort enters notification fan-out or the local preview read contracts.
"""
from dataclasses import replace

from ..providers import ComparisonContext
from ..providers.amazon.clair_offline import OfflineClairHTTP
from ..providers.amazon.production import ClairProviderHTTP
from ..quotas.controls import _control
from ..quotas.service import QuotaDenied, QuotaLedger
from ..quotas.models import ProviderQuotaWindow
from ..quotas.usd import USD_MICROS, FREE_SINGLE_ESTIMATE
from .clair_offline import _clair_attempt
from .execution import ExecutionOutcome, _BoundQuota
from .recurring import RecurringChecks
from .service import JobDenied, RealCheckJobs
from .one_shot_models import ClairOneShotAuthorization

PROVIDER_BASELINES = {'clair': 'clair-pin-provider-receipt-v1'}


class ProviderChecks(RecurringChecks):
    KIND = 'PROVIDER_EXECUTION'

    @staticmethod
    def _stream(session, identifier, *, lock_product=False):
        return RealCheckJobs._stream(session, identifier, lock_product=lock_product, baselines=PROVIDER_BASELINES)

    def _source_origin(self):
        return 'OFFLINE_FIXTURE' if self._target.name == 'test' else 'NATIVE_HTTPS'

    def _authorized(self, session, job, now, user, settings, subscription):
        binding=session.get(ClairOneShotAuthorization,job.id)
        if binding is None:
            return super()._authorized(session,job,now,user,settings,subscription)
        from .one_shot import eligible
        try:
            return (job.sponsor_id==binding.owner_id and job.subscription_id==binding.subscription_id
                and eligible(session,self,binding,job,now))
        except (QuotaDenied,ValueError):
            return False

    def _beneficiaries(self, session, job, product_id, now):
        if session.get(ClairOneShotAuthorization,job.id) is None:
            return super()._beneficiaries(session,job,product_id,now)
        from ..database.models import UserSubscription
        return [session.get(UserSubscription,job.subscription_id)]

    def _record_alert_decisions(self, session, job, product, stream, row, beneficiaries):
        # Only exact, consented PAUSED one-shot beneficiaries. Generic fixture jobs
        # retain their old behavior; no delivery/outbox/event fan-out is called.
        if session.get(ClairOneShotAuthorization, job.id) is not None:
            from ..events.tracking_storage import record_decisions
            record_decisions(session, job, product, stream, row, native_beneficiaries=beneficiaries)

    def _advance_schedule(self, session, job):
        return session.get(ClairOneShotAuthorization,job.id) is None

    def pinned_revision(self, claim):
        with self._transaction() as session:
            job=self._guard(session,claim,kind=self.KIND)
            if job is None: raise QuotaDenied('PROVIDER_CLAIM_REVOKED')
            binding=session.get(ClairOneShotAuthorization,job.id)
            control=_control(session,'clair',self._now(session))
            window=session.get(ProviderQuotaWindow,control.window_id)
            if binding is None and (self._target.name!='test' or window.evidence_mode == FREE_SINGLE_ESTIMATE):
                raise QuotaDenied('EXPLICIT_ONE_SHOT_REQUIRED')
            return binding.approval_revision if binding else None

    def claim_one_shot(self,job_id,*,lease_seconds=90):
        from .one_shot import claim_one_shot
        return claim_one_shot(self,job_id,lease_seconds=lease_seconds)

    def _valid_debit(self, session, debit, provider):
        if debit.billing_unit == 'LEGACY_UNITS':
            return self._target.name == 'test' and super()._valid_debit(session,debit,provider)
        window = session.get(ProviderQuotaWindow,debit.window_id)
        return (provider == 'clair' and window is not None and window.provider_id == provider
            and window.billing_unit == debit.billing_unit == USD_MICROS and debit.units == window.unit_cost)

    def _validate_completion(self, session, job, now, debit):
        if job.source_origin != self._source_origin() or not getattr(self, '_completion_verified', False):
            raise JobDenied('NO_BOUND_PROVIDER_COMPLETION')
        control = _control(session, 'clair', now, revision=self._approval_revision, lock=True)
        if (control.window_id != debit.window_id
                or (job.source_origin == 'NATIVE_HTTPS' and debit.billing_unit != USD_MICROS)):
            raise JobDenied('EXECUTION_BILLING_WINDOW_MISMATCH')
        binding=session.get(ClairOneShotAuthorization,job.id)
        if binding is not None and (binding.window_id != debit.window_id
                or binding.approval_revision != self._approval_revision):
            raise JobDenied('ONE_SHOT_APPROVAL_CHANGED')

    def complete_execution(self, claim, result):
        raise JobDenied('PROVIDER_COMPLETION_REQUIRES_TRANSPORT_PROOF')

    def persist(self, claim, result, wire, revision):
        if self._target.name == 'test':
            valid = type(wire) is OfflineClairHTTP and wire.remaining == 0
        else:
            valid = (type(wire) is ClairProviderHTTP and wire.native_attempted
                     and wire.request_id == claim.request_id)
        if not valid: raise JobDenied('WRONG_PROVIDER_EVIDENCE_ORIGIN')
        self._completion_verified = True; self._approval_revision = revision
        try:
            return super().complete_execution(claim, result)
        finally:
            self._completion_verified = False


class _ProviderBoundQuota(_BoundQuota):
    def __init__(self, jobs, ledger, claim):
        if type(jobs) is not ProviderChecks or type(ledger) is not QuotaLedger:
            raise ValueError('Actual provider jobs and quota ledger required')
        if jobs._target != ledger._target:
            raise ValueError('Matching provider job and quota targets required')
        super().__init__(jobs, ledger, claim, 'clair')
        self.revision = None

    def preflight(self):
        if self.revision is None: self.revision=self.jobs.pinned_revision(self.claim)
        self.revision = self.ledger.provider_preflight('clair', revision=self.revision)
        return self.revision

    def authorized(self):
        self.ledger.provider_authorized('clair', self.revision)
        if not self.jobs.execution_authorized(self.claim): raise JobDenied('PROVIDER_CLAIM_REVOKED')

    def expected_remaining(self):
        return self.ledger.expected_provider_remaining('clair', self.revision)

    def usd_billing(self):
        return self.ledger.expected_provider_usd('clair',self.revision)

    def begin_dispatch(self, provider, key):
        self._key(provider, key)
        if not self.jobs.record_execution_intent(self.claim): return False
        if self.ledger.begin_provider_dispatch(provider, key, self.revision) is not True: return False
        self.dispatched = self.jobs.execution_authorized(self.claim)
        return self.dispatched


class ClairProviderExecutor:
    def __init__(self, target):
        self.jobs = ProviderChecks(target)
        self._ledger = QuotaLedger(target)
        self._wire = ClairProviderHTTP()
        self._used = False

    @classmethod
    def offline_fixture(cls, target, responses):
        if target.name != 'test': raise ValueError('Provider fixtures require the dedicated test target')
        value = cls(target)
        value._wire = OfflineClairHTTP(responses)
        return value

    def __enter__(self): return self

    def __exit__(self, *args):
        try: self._ledger.__exit__(*args)
        finally: self.jobs.__exit__(*args)

    async def run(self, claim):
        if self._used: return ExecutionOutcome('NOT_DISPATCHED')
        self._used = True
        request = self.jobs.execution_request(claim)
        if request is None: return ExecutionOutcome('NOT_DISPATCHED')
        if self.jobs._target.name == 'test' and type(self._wire) is not OfflineClairHTTP:
            return ExecutionOutcome('NOT_DISPATCHED')
        if self.jobs._target.name != 'test' and type(self._wire) is not ClairProviderHTTP:
            return ExecutionOutcome('NOT_DISPATCHED')
        bound = _ProviderBoundQuota(self.jobs, self._ledger, claim)
        try:
            bound.preflight()
        except QuotaDenied:
            return ExecutionOutcome('NOT_DISPATCHED')
        result = await _clair_attempt(self._wire, request, bound, claim)
        if not bound.dispatched:
            self.jobs.defer_execution(claim)
            return ExecutionOutcome('NOT_DISPATCHED')
        result = replace(result, comparison=ComparisonContext('clair', request.context.tracking,
            result.comparison.verified_pin, PROVIDER_BASELINES['clair']))
        try:
            identifier = self.jobs.persist(claim, result, self._wire, bound.revision)
        except QuotaDenied:
            return ExecutionOutcome('REJECTED')
        return ExecutionOutcome('PERSISTED', identifier) if identifier else ExecutionOutcome('REJECTED')
