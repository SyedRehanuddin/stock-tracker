"""Lazy construction and documentation of the fixed private alert boundary."""
import pytest
from backend.app.main import create_app

PATH='/api/watchlist/{subscription_id}/clair-private/streams/{stream_id}/alert-preferences'

@pytest.mark.parametrize('options',[{}, {'tracking_preview':True}, {'clair_private':True}, {'tracking_preview':True,'clair_private':'true'}])
def test_private_alert_routes_are_absent_without_both_literal_gates(options):
    assert PATH not in create_app(**options).openapi()['paths']

def test_private_alert_schema_exposes_exact_bounded_replacement_only():
    paths=create_app(tracking_preview=True,clair_private=True).openapi()['paths']
    assert set(paths[PATH])=={'get','put'}
    schema=paths[PATH]['put']['requestBody']['content']['application/json']['schema']
    assert set(schema['required'])=={'target_price','restock_enabled'}
    assert schema['additionalProperties'] is False
    assert schema['properties']['target_price']['anyOf'][0]['properties']['amount']['type']=='string'
