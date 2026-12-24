"""Bounded local preference writes: real schemas/security, no external services."""
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from backend.app.main import create_app

PATH = f'/api/watchlist/{uuid4()}/streams/{uuid4()}/alert-preferences'


def test_default_app_does_not_publish_mutations_or_accept_request_toggles(monkeypatch):
    monkeypatch.setenv('TRACKING_PREVIEW', 'true')
    with TestClient(create_app(), base_url='https://localhost:5173', client=('127.0.0.1', 50000)) as client:
        assert client.put(PATH + '?tracking_preview=true', json={}).status_code == 404
        assert not any('/streams' in path for path in client.get('/openapi.json').json()['paths'])


def test_preview_put_is_documented_only_on_explicit_construction():
    schema = create_app(tracking_preview=True).openapi()
    route = schema['paths']['/api/watchlist/{subscription_id}/streams/{stream_id}/alert-preferences']
    assert 'put' in route and 'get' in route


@pytest.mark.parametrize('amount', ['0', '100.250001', '1000000000000.000000'])
def test_exact_inr_strings_are_preserved(amount):
    from backend.app.tracking_preferences.schemas import PreferenceInput
    data = PreferenceInput.model_validate({'target_price': {'amount': amount, 'currency': 'INR'}, 'restock_enabled': True})
    assert str(data.target_price.amount) == amount


@pytest.mark.parametrize('amount', [1, 1.25, True, '', '-1', 'NaN', 'Infinity', '1e2', '+1', ' 1', '.1',
                                    '01', '1.0000001', '1000000000000.000001', '9' * 100])
def test_unsafe_money_cannot_be_coerced_or_rounded(amount):
    from pydantic import ValidationError
    from backend.app.tracking_preferences.schemas import PreferenceInput
    with pytest.raises(ValidationError):
        PreferenceInput.model_validate({'target_price': {'amount': amount, 'currency': 'INR'}, 'restock_enabled': False})


@pytest.mark.parametrize('body', [
    {}, {'target_price': None}, {'target_price': None, 'restock_enabled': 1},
    {'target_price': None, 'restock_enabled': 'true'},
    {'target_price': {'amount': '1', 'currency': 'USD'}, 'restock_enabled': False},
    {'target_price': None, 'restock_enabled': False, 'origin': 'LIVE'},
    {'target_price': {'amount': '1', 'currency': 'INR', 'simulated': False}, 'restock_enabled': True},
])
def test_mutations_require_complete_strict_allowlisted_schema(body):
    from pydantic import ValidationError
    from backend.app.tracking_preferences.schemas import PreferenceInput
    with pytest.raises(ValidationError): PreferenceInput.model_validate(body)


def test_preview_openapi_request_schema_has_resolvable_money_definition():
    schema = create_app(tracking_preview=True).openapi()
    request_schema = schema['paths']['/api/watchlist/{subscription_id}/streams/{stream_id}/alert-preferences']['put']['requestBody']['content']['application/json']['schema']
    def check(value):
        if isinstance(value, dict):
            if '$ref' in value:
                node = schema
                for part in value['$ref'].removeprefix('#/').split('/'):
                    assert part in node, 'Unresolvable published request definition'
                    node = node[part]
            for nested in value.values(): check(nested)
        elif isinstance(value, list):
            for nested in value: check(nested)
    check(request_schema)
