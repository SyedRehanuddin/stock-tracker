"""Authenticated bounded private browsing tokens; no database or provider I/O."""
import importlib
from contextlib import contextmanager

import pytest

from backend.app.auth.service import AuthFailure

KEY = b'fictional cursor key ' + bytes(range(32))


def codec():
    return importlib.import_module('backend.app.real_checks.private_pages')


def test_cursor_roundtrip_is_session_context_and_resource_bound():
    module = codec()
    payload = {'sequence': 5000, 'anchor': 4901, 'direction': 'older',
               'expires': 2000000000, 'visibility': '100:101:'}
    value = module.encode_page_cursor('server-held-bearer', 'owner/session/context/history/100', payload, server_key=KEY)
    assert len(value) <= 4096 and 'server-held-bearer' not in value
    assert module.decode_page_cursor('server-held-bearer', 'owner/session/context/history/100', value, server_key=KEY, now=1999999999) == payload
    for token, binding, cursor, now in [
        ('other-session', 'owner/session/context/history/100', value, 1999999999),
        ('server-held-bearer', 'owner/session/context/decisions/100', value, 1999999999),
        ('server-held-bearer', 'other-owner/context/history/100', value, 1999999999),
        ('server-held-bearer', 'owner/session/context/history/1', value, 1999999999),
        ('server-held-bearer', 'owner/session/context/history/100', value[:-1] + ('A' if value[-1] != 'A' else 'B'), 1999999999),
        ('server-held-bearer', 'owner/session/context/history/100', value, 2000000000),
    ]:
        with pytest.raises(AuthFailure) as failure:
            module.decode_page_cursor(token, binding, cursor, server_key=KEY, now=now)
        assert failure.value.status == 422


def test_bearer_holder_cannot_forge_pinned_cursor_bounds():
    import base64
    import hashlib
    import hmac
    import json
    module = codec()
    token = 'owner-knows-their-own-session-bearer'
    binding = 'owner/session/context/history/100'
    payload = {'sequence':5000,'anchor':4901,'direction':'older',
               'expires':2000000000,'visibility':'100:101:'}
    original = module.encode_page_cursor(token,binding,payload,server_key=KEY)
    decoded = base64.urlsafe_b64decode(original+'='*((-len(original))%4))
    data = json.loads(decoded[:-32])
    data.update(expires=2100000000,sequence=9000,visibility='100:9001:')
    raw = json.dumps(data,separators=(',',':'),sort_keys=True).encode('ascii')
    # Possession of the bearer plus an authentic cursor must not be sufficient.
    owner_key = hmac.digest(token.encode(),b'stocktracker/private-pages/v1','sha256')
    forged = base64.urlsafe_b64encode(raw+hmac.digest(owner_key,raw,hashlib.sha256)).rstrip(b'=').decode()
    with pytest.raises(AuthFailure):
        module.decode_page_cursor(token,binding,forged,server_key=KEY,now=1999999999)


def test_server_key_is_required_and_rotating_it_rejects_old_cursors():
    module = codec()
    payload = {'sequence':1,'anchor':1,'direction':'older','expires':2000000000,'visibility':'100:101:'}
    valid = module.encode_page_cursor('owner-token','binding',payload,server_key=KEY)
    with pytest.raises(AuthFailure) as failure:
        module.decode_page_cursor('owner-token','binding',valid,server_key=b'other key '*4,now=1999999999)
    assert failure.value.status == 422
    for key in (None, b'', b'short', 'not bytes'):
        with pytest.raises(AuthFailure) as failure:
            module.NativePages(None,cursor_key=key)
        assert failure.value.status == 503


@pytest.mark.parametrize('value', ['', 'a'*4097, 'a=', 'é', 'a.b.c', '[]'])
def test_malformed_cursor_is_rejected(value):
    with pytest.raises(AuthFailure):
        codec().decode_page_cursor('secret', 'binding', value, server_key=KEY, now=0)


def test_query_bounds_reject_duplicates_unknowns_and_long_noncanonical_values():
    from starlette.requests import Request
    module = codec()
    def parse(query):
        return module.page_parameters(Request({'type': 'http', 'query_string': query.encode()}), history=False)
    assert parse('') == (100, None)
    assert parse('limit=1') == (1, None)
    for query in ['limit=0', 'limit=101', 'limit=01', 'limit=+1', 'limit=1&limit=1',
                  'cursor=', 'cursor='+'a'*4097, 'after_sequence=1', 'limit='+'1'*10000]:
        with pytest.raises(AuthFailure):
            parse(query)


@pytest.mark.parametrize('method', ['history_page', 'decision_page'])
def test_database_failures_are_translated_to_sanitized_page_unavailability(monkeypatch, method):
    from backend.app.database.session import DatabaseOperationError
    module = codec()
    @contextmanager
    def unavailable(*args, **kwargs):
        raise DatabaseOperationError('private unsafe database diagnostic')
        yield
    monkeypatch.setattr(module.NativePages, '_owned', unavailable)
    with pytest.raises(AuthFailure) as failure:
        getattr(module.NativePages(None,cursor_key=KEY), method)('token', 'subscription', 'stream')
    assert failure.value.status == 503
    assert 'unsafe' not in failure.value.detail
