"""Strict account-security HTTP contracts without accessing a database."""
from uuid import uuid4
import pytest
from fastapi.testclient import TestClient
from starlette.requests import Request
from backend.app.main import create_app
from backend.app.auth.routes import peer

OPERATIONS = [('GET', '/api/auth/sessions'), ('DELETE', '/api/auth/sessions/' + str(uuid4())),
              ('POST', '/api/auth/logout-all'), ('POST', '/api/auth/change-password'),
              ('POST', '/api/auth/deactivate'), ('POST', '/api/auth/delete-account')]


@pytest.mark.parametrize('method,path', OPERATIONS)
@pytest.mark.parametrize('header', [None, 'Basic FICTIONAL', 'Bearer bad', 'Bearer ' + 'x' * 500])
def test_new_routes_require_real_bearer_and_never_reflect_input(method, path, header):
    with TestClient(create_app()) as client:
        headers = {} if header is None else {'Authorization': header}
        result = client.request(method, path, headers=headers, json={})
        assert result.status_code == 401
        assert result.json() == {'detail': 'Authentication required.'}
        assert result.headers['cache-control'] == 'no-store'


@pytest.mark.parametrize('path,body', [
    ('logout-all', {}), ('logout-all', {'current_password': ''}),
    ('logout-all', {'current_password': 'x', 'user_id': str(uuid4())}),
    ('change-password', {'current_password': 'x', 'new_password': 'short'}),
    ('change-password', {'current_password': 'x', 'new_password': ' ' * 20}),
    ('change-password', {'current_password': 'x', 'new_password': 'x' * 129}),
    ('change-password', {'current_password': 'x', 'new_password': 'FICTIONAL\nPASSWORD 42'}),
    ('change-password', {'current_password': 'x', 'new_password': 123456789012345}),
    ('change-password', {'current_password': 'x', 'new_password': 'A fictional password 42!', 'role': 'ADMIN'}),
    ('delete-account', {'current_password': 'x'}), ('delete-account', {'current_password': 'x', 'confirmation': 'delete'}),
    ('delete-account', {'current_password': 'x', 'confirmation': 'DEACTIVATE'}),
    ('deactivate', {'current_password': 'x'}), ('deactivate', {'current_password': 'x', 'confirmation': True}),
    ('deactivate', {'current_password': 'x', 'confirmation': 'deactivate'}),
    ('deactivate', {'current_password': 'x', 'confirmation': 'DEACTIVATE', 'status': 'ACTIVE'}),
])
def test_strict_security_bodies_are_redacted(path, body):
    with TestClient(create_app()) as client:
        result = client.post('/api/auth/' + path, headers={'Authorization': 'Bearer ' + 'A' * 43}, json=body)
        assert result.status_code == 422
        assert result.json() == {'detail': 'Invalid request.'}
        assert result.headers['cache-control'] == 'no-store'


@pytest.mark.parametrize('source,expected', [
    ('2001:0db8:0000::1', '2001:db8::1'), ('2001:db8::1', '2001:db8::1'),
    ('::ffff:192.0.2.1', '192.0.2.1'), ('fe80::1%fictional', 'fe80::1'),
    ('192.0.2.1', '192.0.2.1'), ('fictional-peer', 'fictional-peer'),
])
def test_peer_buckets_canonicalize_ip_and_ignore_forwarded_headers(source, expected):
    request = Request({'type': 'http', 'client': (source, 5000), 'headers': [(b'x-forwarded-for', b'198.51.100.99')]})
    assert peer(request) == expected


@pytest.mark.parametrize('query', ['limit=0', 'limit=101', 'cursor=not-a-uuid'])
def test_session_pagination_is_bounded_and_redacted(query):
    with TestClient(create_app()) as client:
        result = client.get('/api/auth/sessions?' + query, headers={'Authorization': 'Bearer ' + 'A' * 43})
        assert result.status_code == 422 and result.json() == {'detail': 'Invalid request.'}


@pytest.mark.parametrize('method,path', OPERATIONS)
def test_database_failures_on_each_new_endpoint_are_static_no_store(method, path, monkeypatch):
    from backend.app.auth import dependencies
    def failed(): raise RuntimeError('FICTIONAL_PRIVATE_URL_PASSWORD_TOKEN')
    monkeypatch.setattr(dependencies, 'load_database_settings', failed)
    body = {'current_password': 'Fictional current password 42!'}
    if path.endswith('change-password'): body['new_password'] = 'Fictional replacement password 77!'
    if path.endswith('deactivate'): body['confirmation'] = 'DEACTIVATE'
    if path.endswith('delete-account'): body['confirmation'] = 'DELETE'
    with TestClient(create_app()) as client:
        result = client.request(method, path, json=body, headers={'Authorization': 'Bearer ' + 'A'*43})
        assert result.status_code == 503
        assert result.json() == {'detail': 'Authentication service unavailable.'}
        assert result.headers['cache-control'] == 'no-store'


@pytest.mark.parametrize('schema,body', [
    ('LoginInput', {'email': 'fictional@example.com', 'password': 'Fictional unsafe \ud800 password'}),
    ('RegisterInput', {'email': 'fictional@example.com', 'password': 'Fictional unsafe \udfff password'}),
    ('PasswordChangeInput', {'current_password': 'Fictional password 42!', 'new_password': 'Fictional unsafe \ud800 password'}),
])
def test_unencodable_passwords_are_validation_errors_not_hashing_failures(schema, body):
    from backend.app.auth import schemas
    from pydantic import ValidationError
    with pytest.raises(ValidationError):
        getattr(schemas, schema)(**body)
