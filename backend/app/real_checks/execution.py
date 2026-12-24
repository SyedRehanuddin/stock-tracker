"""Explicit offline fixture execution only. No worker, network client or secrets."""
from dataclasses import dataclass
from uuid import UUID
from ..providers.amazon.adapters import AmazonScraperAdapter, ClairAdapter
from ..providers.amazon.transport import OfflineTransport
from ..quotas.service import QuotaLedger
from .recurring import RecurringChecks


@dataclass(frozen=True)
class ExecutionOutcome:
    status: str
    observation_id: UUID | None = None


class _BoundQuota:
    """No transaction crosses the intent/ledger/fixture boundaries."""
    def __init__(self, jobs, ledger, claim, provider):
        self.jobs, self.ledger, self.claim, self.provider = jobs, ledger, claim, provider
        self.dispatched = False
        self.reserve_failed = False

    def _key(self, provider, key):
        if provider != self.provider or key != self.claim.request_id:
            raise ValueError('Quota request must match its claimed job')

    def reserve(self, provider, key):
        self._key(provider, key)
        try: return self.ledger.reserve(provider, key)
        except Exception:
            self.reserve_failed = True
            raise

    def begin_dispatch(self, provider, key):
        self._key(provider, key)
        if not self.jobs.record_execution_intent(self.claim): return False
        if self.ledger.begin_dispatch(provider, key) is not True: return False
        self.dispatched = self.jobs.execution_authorized(self.claim)
        return self.dispatched

    def settle(self, provider, key, outcome, *, not_sent=False):
        self._key(provider, key)
        if not self.dispatched or not_sent is not False:
            raise ValueError('Only conservative dispatched settlement is permitted')
        return self.ledger.settle(provider, key, outcome)


class OfflineCheckExecutor:
    def __init__(self, target, transport, *, asa_documented=False):
        if type(asa_documented) is not bool or asa_documented and target.name != 'test':
            raise ValueError('Documented ASA replay requires the guarded test target')
        if type(transport) is not OfflineTransport:
            raise ValueError('Concrete injected offline response data required')
        self._transport = transport
        self._asa_documented = asa_documented
        self.jobs = RecurringChecks(target)
        self._ledger = QuotaLedger(target)

    @classmethod
    def asa_documentation_fixtures(cls, target, responses):
        """Replay response evidence only; no HTTP/auth contract or live target."""
        return cls(target, OfflineTransport(responses), asa_documented=True)

    def __enter__(self): return self

    def __exit__(self, *args):
        try: self._ledger.__exit__(*args)
        finally: self.jobs.__exit__(*args)

    def run(self, claim):
        if type(self._transport) is not OfflineTransport:
            raise ValueError('Offline transport replacement is not permitted')
        request = self.jobs.execution_request(claim)
        if request is None: return ExecutionOutcome('NOT_DISPATCHED')
        if self._asa_documented and request.provider_id != 'amazon-scraper-api':
            return ExecutionOutcome('NOT_DISPATCHED')
        bound = _BoundQuota(self.jobs, self._ledger, claim, request.provider_id)
        cls = AmazonScraperAdapter if request.provider_id == 'amazon-scraper-api' else ClairAdapter
        options = {'documented_billing':True} if self._asa_documented else {}
        result = cls(transport=self._transport, ledger=bound, **options).check_claimed(
            request.identity, request.context, request_id=claim.request_id)
        if not bound.dispatched:
            if bound.reserve_failed: self.jobs.defer_execution(claim)
            return ExecutionOutcome('NOT_DISPATCHED')
        identifier = self.jobs.complete_execution(claim, result)
        return ExecutionOutcome('PERSISTED', identifier) if identifier is not None else ExecutionOutcome('REJECTED')
