"""Read-contract boundaries with synthetic evidence; no sockets or credentials."""
from dataclasses import replace
from decimal import Decimal
from types import SimpleNamespace

import pytest

from backend.app.observations.price_history import EvidenceOrigin, history_scope, project_history
from backend.app.providers import Availability, Price, ProductImage, ProductMetadata, ReferencePrice, ReferencePriceKind, CustomerRating
from backend.tests.test_price_history import row, stored


def test_local_preview_requires_explicit_enablement_https_and_loopback():
    from backend.app.tracking_reads.policy import local_preview_allowed
    def request(enabled=False, scheme='https', host='localhost:5173', peer='127.0.0.1', site=None):
        return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(tracking_preview=enabled)),
            scope={'scheme': scheme}, headers={'host': host, **({'sec-fetch-site': site} if site else {})},
            client=SimpleNamespace(host=peer))
    assert local_preview_allowed(request(True))
    for value in [request(), request('true'), request(True, scheme='http'),
                  request(True, host='example.com'), request(True, peer='203.0.113.1'),
                  request(True, site='cross-site')]:
        assert not local_preview_allowed(value)


@pytest.mark.parametrize('origin', list(EvidenceOrigin))
def test_summary_keeps_nonlive_provenance_and_validated_optional_metadata(origin):
    from backend.app.tracking_reads.projection import summary_response
    product, stream = stored()
    attempt = row(product, stream, 1, '80')
    kind = None
    if origin == EvidenceOrigin.OFFLINE_FIXTURE:
        from uuid import uuid4
        attempt.real_job_id, kind = uuid4(), 'OFFLINE_EXECUTION'
    result = project_history(history_scope(product, stream, origin), product, stream,
        [(attempt, kind)], through_sequence=1)
    from backend.app.observations.tracking import restore_observation
    evidence = replace(restore_observation(attempt, stream, product), metadata=ProductMetadata(
        ProductImage('https://m.media-amazon.com/images/I/synthetic.jpg'),
        ReferencePrice(Price(Decimal('100'), 'INR', False), ReferencePriceKind.MRP),
        CustomerRating(Decimal('4.2'), 10)))
    body = summary_response(result, evidence).model_dump(mode='json', exclude_none=True)
    assert body['preview_only'] and not body['live_verified']
    assert body['scope']['origin'] == origin
    assert body['latest']['current_price'] == {'amount': '80', 'currency': 'INR'}
    assert body['latest']['discount_percentage'] == '20.00'
    assert body['latest']['ratings_count'] == 10
    assert 'reviews_count' not in body['latest']
    assert body['extrema']['lowest']['amount'] == '80'


@pytest.mark.parametrize('state,amount', [(Availability.UNKNOWN, None), (Availability.UNAVAILABLE, None)])
def test_gap_summary_never_invents_a_price_or_optional_metadata(state, amount):
    from backend.app.tracking_reads.projection import summary_response
    product, stream = stored()
    attempt = row(product, stream, 1, amount, state)
    history = project_history(history_scope(product, stream, EvidenceOrigin.UNVERIFIED), product,
        stream, [(attempt, None)], through_sequence=1)
    body = summary_response(history, None).model_dump(mode='json', exclude_none=True)
    assert body['latest']['availability'] == state
    assert 'current_price' not in body['latest'] and 'image_url' not in body['latest']
    assert body['latest']['gap_reason'] in {'UNKNOWN', 'MISSING_PRICE'}


def test_latest_point_is_independent_of_the_requested_history_page():
    product, stream = stored()
    history = project_history(history_scope(product, stream, EvidenceOrigin.UNVERIFIED), product,
        stream, [(row(product, stream, i, str(i)), None) for i in range(1, 4)], through_sequence=3, limit=1)
    assert history.points[0].sequence == 1 and history.latest_point.sequence == 3


def test_response_size_bound_rejects_instead_of_truncating_evidence():
    from backend.app.auth.service import AuthFailure
    from backend.app.tracking_reads.projection import bounded_response
    from pydantic import BaseModel
    class Payload(BaseModel):
        value: str
    with pytest.raises(AuthFailure) as caught:
        bounded_response(Payload(value='x' * 131073))
    assert caught.value.status == 503


@pytest.mark.parametrize('host', ['localhost:bad', 'localhost:99999', 'localhost/path', 'user@localhost', 'localhost?x=1'])
def test_preview_rejects_malformed_hosts(host):
    from backend.app.tracking_reads.policy import local_preview_allowed
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(tracking_preview=True)),
        scope={'scheme': 'https'}, headers={'host': host}, client=SimpleNamespace(host='127.0.0.1'))
    assert not local_preview_allowed(request)


@pytest.mark.parametrize('reference', [None, '0', '60'])
def test_absent_or_incomparable_reference_never_creates_a_discount(reference):
    from backend.app.tracking_reads.projection import summary_response
    from backend.app.observations.tracking import restore_observation
    product, stream = stored(); attempt = row(product, stream, 1, '80')
    history = project_history(history_scope(product, stream, EvidenceOrigin.UNVERIFIED), product,
        stream, [(attempt, None)], through_sequence=1)
    metadata = ProductMetadata(reference_price=ReferencePrice(Price(Decimal(reference), 'INR', False),
        ReferencePriceKind.MRP)) if reference is not None else None
    result = replace(restore_observation(attempt, stream, product), metadata=metadata)
    body = summary_response(history, result).model_dump(mode='json', exclude_none=True)
    assert 'discount_percentage' not in body['latest'] and 'reference_price' not in body['latest']


@pytest.mark.parametrize('bad', [Decimal('1e30'), Decimal('0.0000001'), Decimal('NaN'), Decimal('-1')])
def test_money_response_rejects_unbounded_or_invalid_numbers(bad):
    from pydantic import ValidationError
    from backend.app.tracking_reads.schemas import Money
    with pytest.raises(ValidationError): Money(amount=bad)


def test_summary_rejects_mismatched_metadata_identity():
    from backend.app.auth.service import AuthFailure
    from backend.app.tracking_reads.projection import summary_response
    from backend.app.observations.tracking import restore_observation
    from backend.app.providers import ProductIdentity
    product, stream = stored(); attempt = row(product, stream, 1, '80')
    history = project_history(history_scope(product, stream, EvidenceOrigin.UNVERIFIED), product,
        stream, [(attempt, None)], through_sequence=1)
    bad = replace(restore_observation(attempt, stream, product), identity=ProductIdentity('amazon-in', 'B0WRONG001'))
    with pytest.raises(AuthFailure) as caught: summary_response(history, bad)
    assert caught.value.status == 503
