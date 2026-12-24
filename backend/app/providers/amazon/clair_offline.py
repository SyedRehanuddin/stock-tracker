"""Concrete data-only Clair HTTPS replay. No secret source or native HTTP client.

Uses the quarantined production request/streaming/settlement mechanics, but its
only client is an HTTPX MockTransport over injected bytes. Public exchange stays
disabled. No application registry/worker imports or constructs this harness.
"""
import asyncio
from collections import deque
from threading import Lock

import httpx2

from ..models import ErrorCode
from .http_policy import CLAIR_CONTRACT, ServerCredential
from .secure_http import SecureHTTPTransport
from .transport import HTTPResponse, OfflineFailure, TransportFailure


class _FixtureCredentialSource:
    def resolve(self, provider_id):
        if provider_id != 'clair':
            raise TransportFailure()
        return ServerCredential('clair', 'OFFLINE_CLAIR_FIXTURE')


class _Bytes(httpx2.AsyncByteStream):
    def __init__(self, body):
        self.body = body

    async def __aiter__(self):
        for offset in range(0, len(self.body), 16384):
            await asyncio.sleep(0)
            yield self.body[offset:offset+16384]


class OfflineClairHTTP(SecureHTTPTransport):
    """Exact-type data harness, never an injected callback, secret or live client."""
    def __init__(self, responses):
        values = tuple(responses)
        if (not 1 <= len(values) <= 16
                or any(type(r) is not HTTPResponse and type(r) is not OfflineFailure for r in values)
                or any(type(r) is HTTPResponse and (type(r.body) is not bytes or len(r.body) > 2*1024*1024)
                       for r in values)):
            raise ValueError('Bounded explicit synthetic HTTP responses required')
        super().__init__(_FixtureCredentialSource())
        self._responses, self._lock = deque(values), Lock()

    @property
    def remaining(self):
        with self._lock:
            return len(self._responses)

    def _contract(self, provider_id):
        if provider_id != 'clair':
            raise TransportFailure()
        return CLAIR_CONTRACT

    async def _reply(self, request):
        with self._lock:
            if not self._responses:
                raise TransportFailure(ErrorCode.TEMPORARY_FAILURE)
            raw = self._responses.popleft()
        if raw == OfflineFailure.TIMEOUT:
            raise httpx2.ReadTimeout('Offline timeout')
        if raw == OfflineFailure.FAILURE:
            raise httpx2.ConnectError('Offline connection failure')
        return httpx2.Response(302 if raw.redirected else raw.status,
            headers={'Content-Type':raw.content_type, 'Content-Encoding':raw.content_encoding},
            stream=_Bytes(raw.body))

    def _client(self, budget):
        # No callback/client/URL injection surface. This cannot construct native IO.
        return httpx2.AsyncClient(transport=httpx2.MockTransport(self._reply),
            verify=True, trust_env=False, follow_redirects=False, proxy=None, auth=None,
            timeout=httpx2.Timeout(connect=budget.connect_seconds, read=budget.read_seconds,
                                  write=5, pool=1))
