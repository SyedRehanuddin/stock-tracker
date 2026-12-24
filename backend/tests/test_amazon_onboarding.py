"""Offline admission syntax and browser-fixture proof boundaries; no configuration."""
from types import SimpleNamespace as Row
from uuid import uuid4

import pytest
from pydantic import ValidationError
from backend.app.watchlist.schemas import AmazonEntry
from backend.app.observations.tracking import tracking_product, _offer_key
from backend.app.providers import AmazonTrackingScope, OfferContext, ProductIdentity, TrackingMode
from backend.tests.amazon_onboarding_browser_harness import validate_empty_products


@pytest.mark.parametrize('value', ['b0gqtshllr', 'https://amazon.in/gp/product/B0GQTSHLLR',
    'https://m.amazon.in/gp/aw/d/B0GQTSHLLR', 'https://www.amazon.in/Example/dp/B0GQTSHLLR?tag=example'])
def test_existing_offline_normalizer_canonicalizes_admission(value):
    data=AmazonEntry(input=value,country='in',pin='700001',label='  Mine  ')
    assert data.input=='B0GQTSHLLR' and data.label=='Mine'


@pytest.mark.parametrize('value', ['http://amazon.in/dp/B0GQTSHLLR', 'https://amazon.in@evil.invalid/dp/B0GQTSHLLR',
    'https://amazon.in/dp/B0GQTSHLLR?asin=B0DRD8D59Z', 'https://amazon.in/dp/B0GQTSHLLR#https://evil.invalid',
    'https://amazon.in:443/dp/B0GQTSHLLR', 'https://amazon.in/dp/%42B0GQTSHLLR'])
def test_admission_preserves_normalization_security(value):
    with pytest.raises(ValidationError): AmazonEntry(input=value,country='in',pin='700001')


def test_browser_cleanup_refuses_changed_provider_pin_or_claimed_metadata():
    context=OfferContext(tracking=AmazonTrackingScope(TrackingMode.PIN_SPECIFIC,'700001'))
    p=tracking_product(ProductIdentity('amazon-in','B0GQTSHLLR'),context,'Amazon India · B0GQTSHLLR')
    p.id=uuid4()
    fields=dict(id=uuid4(),product_id=p.id,namespace=p.namespace,external_id=p.external_id,
        tracking_context=p.delivery_region,simulated=False,provider_id='clair',offer_key=_offer_key(context),
        offer_seller_id=None,offer_condition=None,baseline_version='clair-pin-provider-receipt-v1')
    validate_empty_products([p],[Row(**fields)])
    for change in [{'provider_id':'foreign'}, {'tracking_context':'PIN:110001'},
                   {'baseline_version':'offline-fixture'}, {'simulated':True}]:
        with pytest.raises(ValueError): validate_empty_products([p],[Row(**(fields|change))])
    with pytest.raises(ValueError): validate_empty_products([p],[])
    p.display_name='Unverified source title'
    with pytest.raises(ValueError): validate_empty_products([p],[Row(**fields)])
