"""Offline mock catalog and personal watchlist input/config contracts."""
import pytest
from pydantic import ValidationError


def test_catalog_uses_existing_fixtures_without_checks(monkeypatch):
    from backend.app.providers.mock import MockStockProvider, _default_products
    from backend.app.watchlist.catalog import catalog, resolve
    from backend.app.providers.models import ProductIdentity, OfferContext
    def denied(*a,**kw):raise AssertionError('Stock checks are outside watchlist scope')
    monkeypatch.setattr(MockStockProvider,'check',denied)
    entries=catalog()
    assert len(entries)==3 and entries==catalog()
    assert {(p.namespace,p.product_id,p.display_name) for p in entries}=={
        (p.identity.namespace,p.identity.product_id,p.name) for p in _default_products()}
    assert all(p.simulated is True and p.display_name.startswith('[SIMULATED] ') for p in entries)
    assert all('availability' not in p.model_dump() and 'price' not in p.model_dump() for p in entries)
    assert resolve(ProductIdentity('mock','SIM-ORBIT-MOUSE'),OfferContext()).name.startswith('[SIMULATED]')


@pytest.mark.parametrize('identity,context',[
    (('amazon','SIM-ORBIT-MOUSE'),{}),(('mock','SIM-UNKNOWN'),{}),
    (('mock','SIM-ORBIT-MOUSE'),{'seller_id':'arbitrary'}),
    (('mock','https://example.invalid/product'),{})])
def test_catalog_resolves_only_exact_fixture_identity_and_context(identity,context):
    from backend.app.providers.models import ProductIdentity,OfferContext
    from backend.app.watchlist.catalog import resolve
    assert resolve(ProductIdentity(*identity),OfferContext(**context)) is None


def test_label_is_personal_trimmed_optional_and_null_clears():
    from backend.app.watchlist.schemas import AddEntry,LabelUpdate
    assert AddEntry(product_id='SIM-ORBIT-MOUSE',label='  My mouse  ').label=='My mouse'
    assert AddEntry(product_id='SIM-ORBIT-MOUSE').label is None
    assert LabelUpdate(label=None).label is None
    assert LabelUpdate(label='x'*120).label=='x'*120


@pytest.mark.parametrize('label',['','   ','x'*121,'a\nb','a\tb','a\x00b','a\x7fb','a\u200bb','a\ud800b',123])
def test_labels_reject_blank_overlong_controls_and_wrong_types(label):
    from backend.app.watchlist.schemas import LabelUpdate
    with pytest.raises(ValidationError):LabelUpdate(label=label)


@pytest.mark.parametrize('payload',[{}, {'product_id':'https://example.invalid/a'},
    {'product_id':'SIM-ORBIT-MOUSE','user_id':'injected'},
    {'product_id':'SIM-ORBIT-MOUSE','simulated':False},
    {'product_id':'SIM-ORBIT-MOUSE','context':{'seller_id':123}},
    {'product_id':'SIM-ORBIT-MOUSE','context':{'url':'https://example.invalid'}}])
def test_add_rejects_missing_malicious_or_protected_fields(payload):
    from backend.app.watchlist.schemas import AddEntry
    with pytest.raises(ValidationError):AddEntry(**payload)


@pytest.mark.parametrize('payload',[{}, {'label':'okay','product_id':'SIM-NEBULA-KEYBOARD'},
    {'label':None,'user_id':'injected'}, {'label':None,'status':'ACTIVE'}])
def test_patch_requires_label_and_forbids_all_protected_fields(payload):
    from backend.app.watchlist.schemas import LabelUpdate
    with pytest.raises(ValidationError):LabelUpdate(**payload)


def test_default_capacity_and_explicit_override():
    from backend.app.watchlist.config import WatchlistSettings
    assert WatchlistSettings.from_environment({}).max_items==5
    assert WatchlistSettings.from_environment({'WATCHLIST_MAX_ITEMS':'2'}).max_items==2


@pytest.mark.parametrize('value',['0','101','five','','-1'])
def test_capacity_rejects_invalid_configuration(value):
    from backend.app.watchlist.config import WatchlistSettings
    with pytest.raises(ValueError):WatchlistSettings.from_environment({'WATCHLIST_MAX_ITEMS':value})
