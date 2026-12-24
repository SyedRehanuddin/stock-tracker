"""Existing saved-evidence contracts; synthetic metadata, no network or display grants."""
from dataclasses import replace
from decimal import Decimal

import pytest

from backend.app.observations.price_history import EvidenceOrigin, history_scope, project_history
from backend.app.observations.tracking import restore_observation
from backend.app.providers import CustomerRating, Price, ProductMetadata, ReferencePrice, ReferencePriceKind
from backend.app.tracking_reads.projection import summary_response
from backend.tests.test_price_history import row, stored


@pytest.mark.parametrize('current,reference,discount', [
    ('4013', '4999', '19.72'), ('4299', '4999', '14.00'), ('0', '10', '100.00'),
    ('1.000001', '2.000002', '50.00'), ('0.66665', '1', '33.34'), ('0.66675', '1', '33.32'),
])
def test_exact_synthetic_reference_discount_agrees_with_frontend(current, reference, discount):
    product, stream = stored()
    attempt = row(product, stream, 1, current)
    history = project_history(history_scope(product, stream, EvidenceOrigin.UNVERIFIED),
        product, stream, [(attempt, None)], through_sequence=1)
    result = replace(restore_observation(attempt, stream, product), metadata=ProductMetadata(
        reference_price=ReferencePrice(Price(Decimal(reference), 'INR', False), ReferencePriceKind.MRP)))
    value = summary_response(history, result).model_dump(mode='json')
    assert value['latest']['discount_percentage'] == discount
    assert Decimal(value['extrema']['highest']['amount']) == Decimal(current)
    assert value['extrema']['price_count'] == 1
    assert value['preview_only'] is True and value['live_verified'] is False


@pytest.mark.parametrize('rating,count', [(Decimal('4.2'), 2313), (None, 0), (None, 10), (Decimal('5'), None)])
def test_rating_count_contract_does_not_invent_written_review_count(rating, count):
    product, stream = stored()
    attempt = row(product, stream, 1, '4299')
    history = project_history(history_scope(product, stream, EvidenceOrigin.UNVERIFIED),
        product, stream, [(attempt, None)], through_sequence=1)
    result = replace(restore_observation(attempt, stream, product), metadata=ProductMetadata(
        rating=CustomerRating(rating, count)))
    value = summary_response(history, result).model_dump(mode='json')
    assert value['latest']['ratings_count'] == count
    assert value['latest']['rating'] == (str(rating) if rating is not None else None)
    assert 'reviews_count' not in value['latest']


def test_native_page_contract_never_implicitly_publishes_optional_source_metadata():
    from backend.app.real_checks.private_pages import NativeHistoryPage
    forbidden = {'title', 'product_name', 'image_url', 'rating', 'ratings_count', 'reference_price', 'discount_percentage'}
    assert forbidden.isdisjoint(NativeHistoryPage.model_fields)
    from backend.app.tracking_reads.schemas import PointResponse
    assert forbidden.isdisjoint(PointResponse.model_fields)
