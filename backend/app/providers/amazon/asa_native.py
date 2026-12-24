"""ASA-only approved URL-key exception. No registry, worker or public activation.

The key exists only in ephemeral backend request memory. No environment/file
secret source, arbitrary endpoint, retry, redirect, SDK or paid fallback exists.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
import logging
import json
from html import unescape
from threading import Lock
from types import SimpleNamespace
from urllib.parse import unquote

import httpx2

from ..models import ErrorCode
from .asa_contract import standard_cost_rejection
from .response_diagnostics import ResponseRejection as Rejection
from .clair_offline import OfflineClairHTTP, _Bytes
from .http_policy import ServerCredential
from .mapping import supported_scope
from .secure_http import SecureHTTPTransport, _Prepared
from .transport import HTTPResponse, OfflineFailure, ProductRequest, TransportFailure, decode_response
from ...products.normalization import normalize_amazon_in_product

ASA_ENDPOINT = 'https://api.amazonscraperapi.com/api/v1/amazon/product'
_NATIVE_HTTP_TYPE = httpx2.AsyncHTTPTransport
_sensitive = ContextVar('asa_sensitive_http', default=False)
_logging_lock = Lock()


def validate_asa_endpoint(endpoint):
    if type(endpoint) is not str or endpoint != ASA_ENDPOINT:
        raise TransportFailure()


def _reject_credential_echo(text, key):
    # Decode known URL/HTML representations with an explicit work bound. If
    # nesting still changes after that bound, reject rather than persist opaque
    # evidence that might contain a credential. Never alter returned product data.
    for _ in range(8):
        if key in text:raise TransportFailure(rejection=Rejection.CREDENTIAL_ECHO)
        decoded=unescape(unquote(text))
        if decoded==text:return
        text=decoded
    raise TransportFailure(rejection=Rejection.CREDENTIAL_ECHO)


@contextmanager
def _private_diagnostics():
    # HTTPX logs full URLs. Sanitize at record creation, before any handler sees
    # message arguments, exception objects or stack details. Other tasks keep
    # their ordinary logging. No request tracing/event hooks are installed.
    with _logging_lock:
        previous = logging.getLogRecordFactory()
        if not getattr(previous, '_stocktracker_asa', False):
            def factory(*args, **kwargs):
                if _sensitive.get():
                    # Sanitize BEFORE an existing factory/tracer can observe
                    # arguments, not merely before the eventual log handler.
                    values=list(args);kwargs=dict(kwargs)
                    for index,name,value in ((4,'msg','ASA HTTPS activity (private request details suppressed)'),
                            (5,'args',()),(6,'exc_info',None),(8,'sinfo',None)):
                        if len(values)>index:values[index]=value
                        elif name in kwargs:kwargs[name]=value
                    record=previous(*values,**kwargs)
                else:record=previous(*args,**kwargs)
                return record
            factory._stocktracker_asa = True
            logging.setLogRecordFactory(factory)
    token = _sensitive.set(True)
    try:
        yield
    finally:
        _sensitive.reset(token)


@dataclass(repr=False)
class ASAOperatorCredential:
    """Hidden operator input only; never parsed from command arguments or env."""
    value: str = field(repr=False)

    def resolve(self, provider):
        if provider != 'amazon-scraper-api': raise TransportFailure()
        try: return ServerCredential(provider, self.value)
        except ValueError: raise TransportFailure(ErrorCode.TEMPORARY_FAILURE) from None

    def clear(self):
        self.value = ''


class _ASAPolicy:
    def _contract(self, provider):
        if provider != 'amazon-scraper-api': raise TransportFailure()
        return SimpleNamespace(endpoint=ASA_ENDPOINT)

    def _prepare(self, request):
        if (type(request) is not ProductRequest or request.provider_id != 'amazon-scraper-api'
                or not supported_scope(request)):
            raise TransportFailure()
        credential = self._credentials.resolve(request.provider_id)
        if type(credential) is not ServerCredential or credential.provider_id != request.provider_id:
            raise TransportFailure()
        self._identity = request.identity
        return _Prepared(request.provider_id, ASA_ENDPOINT,
            {'query': request.identity.product_id, 'domain': 'in', 'api_key': credential.value},
            {'Accept': 'application/json', 'Accept-Encoding': 'identity'})

    def _response_headers(self, headers):
        return tuple(headers.multi_items())

    def _check_headers(self, headers):
        pairs = tuple(headers.multi_items())
        rejection=standard_cost_rejection(HTTPResponse(b'', headers=pairs))
        if rejection is not None:raise TransportFailure(rejection=rejection)
        statuses = headers.get_list('Asa-Source-Status')
        urls = headers.get_list('Asa-Resolved-Url')
        if statuses and statuses != ['200']: raise TransportFailure(rejection=Rejection.SOURCE_STATUS)
        if urls:
            try:
                if (len(urls) != 1 or not urls[0].startswith('https://')
                        or normalize_amazon_in_product(urls[0]).identity != self._identity):
                    raise ValueError()
            except ValueError: raise TransportFailure(ErrorCode.IDENTITY_MISMATCH,rejection=Rejection.SOURCE_IDENTITY) from None

    async def _send_once(self, prepared, state):
        validate_asa_endpoint(prepared.endpoint)
        if (type(prepared) is not _Prepared or prepared.provider_id != 'amazon-scraper-api'
                or set(prepared.parameters) != {'query', 'domain', 'api_key'}
                or prepared.parameters['query'] != self._identity.product_id
                or prepared.parameters['domain'] != 'in'
                or prepared.headers != {'Accept':'application/json','Accept-Encoding':'identity'}):
            raise TransportFailure()
        key = prepared.parameters['api_key']
        try:
            with _private_diagnostics():
                raw = await super()._send_once(prepared, state)
            # Echoed credentials cannot escape into normalized image metadata,
            # diagnostic objects or persistence. Do not log offending evidence.
            _reject_credential_echo(raw.body.decode('utf-8'),key)
            for _,value in raw.headers:_reject_credential_echo(value,key)
            decoded=json.dumps(decode_response(raw,limits=self._budget),ensure_ascii=False,default=str)
            _reject_credential_echo(decoded,key)
            return raw
        finally:
            prepared.parameters.pop('api_key', None)


class OfflineASAHTTP(_ASAPolicy, OfflineClairHTTP):
    def __init__(self, responses, *, key='OFFLINE_ASA_FIXTURE'):
        super().__init__(responses)
        self._credentials = ASAOperatorCredential(key)

    async def _reply(self, request):
        with self._lock:
            if not self._responses: raise TransportFailure(ErrorCode.TEMPORARY_FAILURE)
            raw = self._responses.popleft()
        if raw == OfflineFailure.TIMEOUT: raise httpx2.ReadTimeout('Synthetic timeout')
        if raw == OfflineFailure.FAILURE: raise httpx2.ConnectError('Synthetic failure')
        return httpx2.Response(302 if raw.redirected else raw.status,
            headers=[('Content-Type',raw.content_type),('Content-Encoding',raw.content_encoding),*raw.headers],
            stream=_Bytes(raw.body))


class ASAProviderHTTP(_ASAPolicy, SecureHTTPTransport):
    def __init__(self, credential):
        super().__init__(credential)
        self._bound = None
        self._used = self.native_attempted = False

    def _prepare(self, request):
        self._bound.preflight()
        return super()._prepare(request)

    def _check_client(self, client):
        if type(client._transport) is not _NATIVE_HTTP_TYPE: raise TransportFailure()
        self._bound.authorized()
        self.native_attempted = True

    async def _perform(self, request, *, ledger, claim, deadline=None):
        from ...real_checks.asa_execution import ASABoundQuota
        if (type(ledger) is not ASABoundQuota or ledger.claim != claim or self._used
                or ledger.jobs._target.name != 'dev' or type(self._credentials) is not ASAOperatorCredential
                or request != ledger.jobs.execution_request(claim)):
            raise TransportFailure(ErrorCode.TEMPORARY_FAILURE)
        self._used = True; self._bound = ledger; self.request_id = claim.request_id
        try:
            return await super()._perform(request, ledger=ledger, claim=claim, deadline=deadline)
        finally:
            self._credentials.clear()
            self._bound = None
