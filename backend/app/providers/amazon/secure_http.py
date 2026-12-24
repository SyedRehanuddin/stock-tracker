"""Quarantined HTTPS mechanics; public exchange is unconditionally disabled.

No active application/worker imports this module. Both executable registry
entries are unset. Private mechanics serve the concrete offline Clair wire and
the separately guarded, dormant native wire. Native admission requires actual
job-bound quota, finite operator approval and fresh fencing; no public option
activates it. This base transport never resolves secrets on public exchange.
"""
import asyncio
from dataclasses import dataclass, field
from time import monotonic

import httpx2

from ..base import utc_now
from ..models import ErrorCode
from .adapters import _receipt_valid
from .http_policy import CredentialSource, HTTPBudget, ServerCredential, provider_contract, require_lease
from .mapping import supported_scope
from .transport import HTTPResponse, ProductRequest, TransportFailure, decode_response
from ...quotas.domain import State
from .response_diagnostics import ResponseRejection as Rejection


@dataclass(frozen=True)
class _Prepared:
    provider_id: str
    endpoint: str
    parameters: dict = field(repr=False)
    headers: dict = field(repr=False)


@dataclass
class _WireState:
    status: int | None = None
    complete: bool = False
    deadline: float | None = None


class SecureHTTPTransport:
    def __init__(self, credentials: CredentialSource, *, budget=HTTPBudget()):
        if type(budget) is not HTTPBudget:
            raise ValueError('Validated secure HTTP budget required')
        self._credentials, self._budget = credentials, budget

    async def exchange(self, request):
        # Intentionally no route resolution, credential lookup, quota or client.
        raise TransportFailure(ErrorCode.TEMPORARY_FAILURE)

    def _contract(self, provider_id):
        return provider_contract(provider_id)

    def _valid_receipt(self, row, provider, key, state):
        return _receipt_valid(row,provider,key,state)

    def _check_client(self, client):
        if type(client._transport) is not httpx2.MockTransport:
            raise TransportFailure(ErrorCode.TEMPORARY_FAILURE)

    def _check_headers(self, headers):
        # Diagnostics are never arbitrary strings, credentials or a new grant.
        for name in ('X-Credits-Remaining', 'RateLimit-Limit', 'RateLimit-Remaining'):
            values = headers.get_list(name)
            if values and (len(values) != 1 or not values[0].isascii()
                    or not values[0].isdigit() or len(values[0]) > 9):
                raise TransportFailure(ErrorCode.INVALID_DATA)

    def _response_headers(self, headers):
        return ()

    def _prepare(self, request):
        if type(request) is not ProductRequest or not supported_scope(request):
            raise TransportFailure()
        contract = self._contract(request.provider_id)
        credential = self._credentials.resolve(request.provider_id)
        if type(credential) is not ServerCredential or credential.provider_id != request.provider_id:
            raise TransportFailure(ErrorCode.TEMPORARY_FAILURE)
        if request.provider_id == 'amazon-scraper-api':
            parameters = {'query':request.identity.product_id, 'domain':'in'}
        else:
            parameters = {'asin':request.identity.product_id, 'country':'in', 'zip_code':request.context.tracking.pin}
        return _Prepared(request.provider_id, contract.endpoint, parameters,
            {'Accept':'application/json', 'Accept-Encoding':'identity',
             contract.auth_header:contract.auth_prefix+credential.value})

    @staticmethod
    def _client(budget):
        transport = httpx2.AsyncHTTPTransport(verify=True, trust_env=False, proxy=None,
            retries=0, limits=httpx2.Limits(max_connections=1, max_keepalive_connections=0))
        return httpx2.AsyncClient(transport=transport, verify=True, trust_env=False,
            follow_redirects=False, proxy=None, auth=None,
            timeout=httpx2.Timeout(connect=budget.connect_seconds, read=budget.read_seconds,
                                  write=5, pool=1))

    async def _send_once(self, prepared, state):
        # Recheck code-owned destination even for an internal prepared request.
        if (type(prepared) is not _Prepared
                or self._contract(prepared.provider_id).endpoint != prepared.endpoint):
            raise TransportFailure()
        budget = self._budget
        started = monotonic()
        deadline = started+budget.total_seconds
        if state.deadline is not None:
            deadline = min(deadline, state.deadline)
        if started >= deadline: raise TransportFailure(ErrorCode.TIMEOUT, True)
        async with asyncio.timeout(deadline-started):
            async with self._client(budget) as client:
                # The base/offline wire permits only replay. The dormant native
                # subclass additionally requires actual DB-bound admission.
                self._check_client(client)
                if monotonic() >= deadline: raise TransportFailure(ErrorCode.TIMEOUT, True)
                async with client.stream('GET', prepared.endpoint, params=prepared.parameters,
                                         headers=prepared.headers, follow_redirects=False) as response:
                    state.status = response.status_code
                    if not 200 <= state.status <= 299:
                        try:decode_response(HTTPResponse(b'', status=state.status), limits=budget)
                        except TransportFailure as error:
                            raise TransportFailure(error.code,error.retryable,rejection=Rejection.STATUS) from None
                    headers = response.headers
                    sizes = headers.get_list('content-length')
                    media = headers.get_list('content-type')
                    encodings = headers.get_list('content-encoding')
                    if response.history:raise TransportFailure(rejection=Rejection.REDIRECT)
                    if sum(len(k)+len(v) for k,v in headers.raw)>32768:
                        raise TransportFailure(rejection=Rejection.HEADER_LIMIT)
                    if len(media)!=1:raise TransportFailure(rejection=Rejection.CONTENT_TYPE)
                    if len(encodings)>1 or encodings and encodings[0].lower()!='identity':
                        raise TransportFailure(rejection=Rejection.CONTENT_ENCODING)
                    if (len(sizes)>1 or sizes and (not sizes[0].isascii() or not sizes[0].isdigit() or len(sizes[0])>10)
                            or sizes and 'transfer-encoding' in headers):
                        raise TransportFailure(rejection=Rejection.CONTENT_LENGTH)
                    if sizes and int(sizes[0])>budget.max_response_bytes:
                        raise TransportFailure(rejection=Rejection.BODY_LIMIT)
                    # Reject unsupported content before buffering; no decompression.
                    if media[0].lower().replace(' ', '') not in {'application/json','application/json;charset=utf-8'}:
                        raise TransportFailure(rejection=Rejection.CONTENT_TYPE)
                    self._check_headers(headers)
                    body = bytearray()
                    async for chunk in response.aiter_raw():
                        if monotonic() >= deadline: raise TransportFailure(ErrorCode.TIMEOUT, True)
                        if len(body)+len(chunk)>budget.max_response_bytes: raise TransportFailure(rejection=Rejection.BODY_LIMIT)
                        body.extend(chunk)
                    if sizes and int(sizes[0])!=len(body): raise TransportFailure(rejection=Rejection.BODY_LENGTH)
                    elapsed = monotonic()-started
                    if elapsed >= budget.total_seconds: raise TransportFailure(ErrorCode.TIMEOUT, True)
                    state.complete = True
                    raw = HTTPResponse(bytes(body), status=state.status, content_type=media[0],
                                       elapsed_seconds=elapsed, received_at=utc_now(),
                                       headers=self._response_headers(headers))
                    try:decode_response(raw, limits=budget)
                    except TransportFailure as error:
                        raise TransportFailure(error.code,error.retryable,
                            rejection=Rejection.DEADLINE if error.code==ErrorCode.TIMEOUT else Rejection.JSON_INVALID) from None
                    # Synchronous decoding cannot be preempted by asyncio's timer.
                    if monotonic() >= deadline:
                        raise TransportFailure(ErrorCode.TIMEOUT, True)
        return raw

    async def _perform(self, request, *, ledger, claim, deadline=None):
        """Dormant future quota boundary; returns no availability or observation.

        Ledger must be R4B's actual job-bound quota wrapper at activation, so its
        begin_dispatch revalidates fencing after committing uncertain billing.
        Concrete offline/native wires provide their own admission checks.
        """
        dispatched = False
        state = _WireState(deadline=deadline)
        receipt = raw = failure = None
        try:
            require_lease(claim, self._budget, utc_now())
            prepared = self._prepare(request)
            key = claim.request_id
            receipt = ledger.reserve(request.provider_id, key)
            if not self._valid_receipt(receipt, request.provider_id, key, State.RESERVED):
                raise TransportFailure(ErrorCode.TEMPORARY_FAILURE)
            require_lease(claim, self._budget, utc_now())
            if ledger.begin_dispatch(request.provider_id, key) is not True:
                raise TransportFailure(ErrorCode.TEMPORARY_FAILURE)
            dispatched = True
            require_lease(claim, self._budget, utc_now())
            raw = await self._send_once(prepared, state)
        except TransportFailure as error:
            failure = error if error.rejection is not None else TransportFailure(error.code,error.retryable,
                rejection=Rejection.DEADLINE if error.code==ErrorCode.TIMEOUT else Rejection.UNCLASSIFIED)
        except (TimeoutError, httpx2.TimeoutException):
            failure = TransportFailure(ErrorCode.TIMEOUT, True,rejection=Rejection.DEADLINE)
        except Exception:
            failure = TransportFailure(ErrorCode.TEMPORARY_FAILURE,rejection=Rejection.IO_FAILURE)
        finally:
            if dispatched:
                outcome = State.CHARGED if state.complete and state.status is not None and 200 <= state.status <= 299 else State.UNCERTAIN
                try:
                    settled = ledger.settle(request.provider_id, claim.request_id, outcome)
                    if (not self._valid_receipt(settled, request.provider_id, claim.request_id, outcome)
                            or settled.id != receipt.id or settled.window_id != receipt.window_id):
                        raise ValueError()
                except Exception:
                    failure = TransportFailure(ErrorCode.TEMPORARY_FAILURE,rejection=Rejection.SETTLEMENT)
        if failure is not None: raise failure from None
        return raw
