"""Explicit offline async Clair bridge; not a production executor or worker.

All SQL phases are short synchronous calls which finish before the HTTP await.
No background DB thread can continue committing after coroutine cancellation.
Synthetic evidence remains in R4B's OFFLINE_EXECUTION lifecycle only.
"""
from dataclasses import replace
from time import monotonic

from ..providers.base import utc_now
from ..providers.models import ErrorCode
from ..providers.amazon.clair_offline import OfflineClairHTTP
from ..providers.amazon.http_policy import require_lease
from ..providers.amazon.mapping import clair_result, unknown_result
from ..providers.amazon.transport import TransportFailure, decode_response
from ..quotas.service import QuotaLedger
from .execution import ExecutionOutcome, _BoundQuota
from .recurring import RecurringChecks

CLAIR_LEASE_SECONDS = 90


class OfflineClairExecutor:
    def __init__(self, target, transport):
        if type(transport) is not OfflineClairHTTP:
            raise ValueError('Concrete data-only offline Clair transport required')
        self._transport = transport
        self.jobs = RecurringChecks(target)
        self._ledger = QuotaLedger(target)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        try:
            self._ledger.__exit__(*args)
        finally:
            self.jobs.__exit__(*args)

    async def run(self, claim):
        if type(self._transport) is not OfflineClairHTTP:
            raise ValueError('Offline transport replacement is not permitted')
        try:
            require_lease(claim, self._transport._budget, utc_now())
        except TransportFailure:
            return ExecutionOutcome('NOT_DISPATCHED')
        request = self.jobs.execution_request(claim)
        if request is None or request.provider_id != 'clair':
            return ExecutionOutcome('NOT_DISPATCHED')
        bound = _BoundQuota(self.jobs, self._ledger, claim, 'clair')
        result = await _clair_attempt(self._transport, request, bound, claim)
        # Cancellation/process termination propagate: no fabricated observation;
        # the wire's finally retains debit, and expired intent requires recovery.
        if not bound.dispatched:
            if bound.reserve_failed:
                self.jobs.defer_execution(claim)
            return ExecutionOutcome('NOT_DISPATCHED')
        identifier = self.jobs.complete_execution(claim, result)
        return ExecutionOutcome('PERSISTED', identifier) if identifier is not None else ExecutionOutcome('REJECTED')


async def _clair_attempt(transport, request, bound, claim):
    started = utc_now()
    # One trusted deadline includes quota/wire settlement and the second
    # decode/map. Neither the wire nor synchronous processing may renew it.
    deadline = monotonic()+transport._budget.total_seconds
    try:
        raw = await transport._perform(request, ledger=bound, claim=claim, deadline=deadline)
        if monotonic() >= deadline: raise TransportFailure(ErrorCode.TIMEOUT, True)
        payload = decode_response(raw, limits=transport._budget)
        if monotonic() >= deadline: raise TransportFailure(ErrorCode.TIMEOUT, True)
        result = clair_result(payload,
            request.identity, request.context, started_at=started,
            completed_at=utc_now(), received_at=raw.received_at, limits=transport._budget)
        # Mapping needs an ordered provisional completion; publish the actual
        # post-processing time without changing the trusted response receipt.
        result = replace(result, check_completed_at=utc_now())
        if monotonic() >= deadline: raise TransportFailure(ErrorCode.TIMEOUT, True)
    except TransportFailure as error:
        if monotonic() >= deadline:
            error = TransportFailure(ErrorCode.TIMEOUT, True)
        result = unknown_result(request, started, utc_now(), error.code, error.retryable)
    return result
