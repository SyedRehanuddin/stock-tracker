"""Dormant, explicitly admitted Clair wire. No worker/route/import activates it.

Native execution requires actual job-bound PostgreSQL approval/quota checks;
the default registry and public exchange remain disabled. Secret resolution is
lazy, fixed to one server environment name and never uses frontend/.env loading.
"""
import os

import httpx2

from ..models import ErrorCode
from .http_policy import CLAIR_CONTRACT, ServerCredential
from .secure_http import SecureHTTPTransport
from .transport import ProductRequest, TransportFailure
from ...quotas.usd import usd_receipt_valid, validate_usd_headers

_NATIVE_HTTP_TYPE = httpx2.AsyncHTTPTransport


class ClairCredentialSource:
    def resolve(self, provider_id):
        if provider_id != 'clair': raise TransportFailure(ErrorCode.TEMPORARY_FAILURE)
        try:
            return ServerCredential('clair', os.environ.get('STOCKTRACKER_CLAIR_API_KEY', ''))
        except Exception:
            raise TransportFailure(ErrorCode.TEMPORARY_FAILURE) from None


class ClairProviderHTTP(SecureHTTPTransport):
    def __init__(self):
        super().__init__(ClairCredentialSource())
        self._bound = None
        self._used = self.native_attempted = False

    def _contract(self, provider_id):
        if provider_id != 'clair': raise TransportFailure()
        return CLAIR_CONTRACT

    def _prepare(self, request):
        self._bound.preflight()
        self._bound.usd_billing()  # Credit-only historical windows cannot dispatch native IO.
        return super()._prepare(request)

    def _valid_receipt(self, row, provider, key, state):
        return provider == 'clair' and usd_receipt_valid(row,key,state,self._bound.usd_billing())

    def _check_client(self, client):
        if type(client._transport) is not _NATIVE_HTTP_TYPE:
            raise TransportFailure(ErrorCode.TEMPORARY_FAILURE)
        self._bound.authorized()
        self.native_attempted = True

    def _check_headers(self, headers):
        super()._check_headers(headers)
        # Before state.complete: USD/rate contradictions retain UNCERTAIN.
        # Neither dollars nor rate counters replenish the prepaid ledger.
        validate_usd_headers(headers,self._bound.usd_billing())

    async def _perform(self, request, *, ledger, claim, deadline=None):
        from ...real_checks.provider_execution import _ProviderBoundQuota
        if (type(ledger) is not _ProviderBoundQuota or ledger.claim != claim
                or ledger.jobs._target != ledger.ledger._target
                or ledger.jobs._target.name != 'dev'
                or type(request) is not ProductRequest or request.provider_id != 'clair' or self._used):
            raise TransportFailure(ErrorCode.TEMPORARY_FAILURE)
        # Enforce admission at the wire too: private callers cannot spend a
        # test window or send another ASIN/PIN with an otherwise valid claim.
        if request != ledger.jobs.execution_request(claim):
            raise TransportFailure(ErrorCode.TEMPORARY_FAILURE)
        self._used = True; self._bound = ledger
        self.request_id = claim.request_id
        try:
            return await super()._perform(request, ledger=ledger, claim=claim, deadline=deadline)
        finally:
            self._bound = None
