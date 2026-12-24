"""Invariants shared by present and future availability providers."""

from dataclasses import FrozenInstanceError, replace
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from backend.app.providers import (
    Availability, ErrorCode, OfferContext, Price, ProductIdentity,
    ProductValidationError, ProviderError, StockResult,
)

NOW = datetime(2026, 10, 17, 12, tzinfo=UTC)


def result(**changes):
    values = dict(
        identity=ProductIdentity("mock", "SIM-TEST"), context=OfferContext(),
        provider_id="mock-stock", simulated=True,
        product_name="[SIMULATED] Test Object", availability=Availability.AVAILABLE,
        check_started_at=NOW, check_completed_at=NOW + timedelta(seconds=2),
        observed_at=NOW - timedelta(seconds=5),
    )
    values.update(changes)
    return StockResult(**values)


def test_identity_normalizes_whitespace_and_namespace_without_assuming_asins():
    identity = ProductIdentity(" Mock ", " SIM-TEST ")
    assert identity.namespace == "mock"
    assert identity.product_id == "SIM-TEST"
    assert identity == ProductIdentity("mock", "SIM-TEST")


@pytest.mark.parametrize("namespace,identifier", [("", "SIM-X"), ("mock", ""),
    ("mock", "  "), (None, "SIM-X"), ("mock", None), ("mock", 123)])
def test_invalid_identity_is_an_explicit_validation_failure(namespace, identifier):
    with pytest.raises(ProductValidationError) as failure:
        ProductIdentity(namespace, identifier)
    assert failure.value.code == ErrorCode.INVALID_IDENTIFIER


def test_identity_and_offer_context_are_immutable_and_distinct():
    identity = ProductIdentity("mock", "SIM-TEST")
    with pytest.raises(FrozenInstanceError):
        identity.product_id = "SIM-OTHER"
    assert OfferContext(seller_id="SIM-A") != OfferContext(seller_id="SIM-B")
    assert OfferContext(delivery_region="SIM-NORTH") != OfferContext(delivery_region="SIM-SOUTH")
    assert OfferContext(condition="new") != OfferContext(condition="used")


@pytest.mark.parametrize("field", ["seller_id", "delivery_region", "condition"])
def test_blank_context_is_not_a_wildcard(field):
    with pytest.raises(ValueError):
        OfferContext(**{field: " "})


def test_price_is_explicitly_simulated_and_uses_decimal():
    price = Price(Decimal("12.50"), "SIM", simulated=True)
    assert price.amount == Decimal("12.50")
    assert price.simulated is True
    with pytest.raises(FrozenInstanceError):
        price.simulated = False


@pytest.mark.parametrize("amount", [Decimal("-1"), Decimal("NaN"), Decimal("Infinity"), 1.5])
def test_invalid_prices_are_rejected(amount):
    with pytest.raises(ValueError):
        Price(amount, "SIM", simulated=True)


@pytest.mark.parametrize("currency", ["", "sim", "12A", "SIMULATED"])
def test_currency_must_be_an_explicit_three_letter_code(currency):
    with pytest.raises(ValueError):
        Price(Decimal("1"), currency, simulated=True)


def test_result_preserves_observation_and_completion_as_separate_utc_instants():
    offset = timezone(timedelta(hours=5, minutes=30))
    observation = NOW.astimezone(offset)
    value = result(observed_at=observation)
    assert value.observed_at == NOW
    assert value.observed_at.tzinfo is UTC
    assert value.check_started_at.tzinfo is UTC
    assert value.check_completed_at.tzinfo is UTC
    assert value.observed_at < value.check_completed_at
    assert value.successful is True


@pytest.mark.parametrize("field", ["observed_at", "check_started_at", "check_completed_at"])
def test_naive_timestamps_are_rejected(field):
    with pytest.raises(ValueError):
        result(**{field: NOW.replace(tzinfo=None)})


@pytest.mark.parametrize("state", [Availability.AVAILABLE, Availability.UNAVAILABLE])
def test_known_stock_cannot_have_an_error(state):
    with pytest.raises(ValueError):
        result(availability=state, error=ProviderError(ErrorCode.TIMEOUT, "Simulated timeout", True))


def test_unknown_requires_an_explanation_and_is_not_a_successful_check():
    with pytest.raises(ValueError):
        result(availability=Availability.UNKNOWN)
    value = result(availability=Availability.UNKNOWN,
        error=ProviderError(ErrorCode.UNKNOWN_AVAILABILITY, "Source has no clear status"))
    assert value.successful is False


def test_missing_product_can_retain_requested_identity_without_invented_name_or_observation():
    value = result(product_name=None, observed_at=None, availability=Availability.UNKNOWN,
        error=ProviderError(ErrorCode.PRODUCT_NOT_FOUND, "Simulated item not found"))
    assert value.identity.product_id == "SIM-TEST"
    assert value.product_name is None
    assert value.observed_at is None
    assert not value.successful


@pytest.mark.parametrize("changes", [
    {"observed_at": None}, {"product_name": None}, {"provider_id": ""},
    {"availability": "AVAILABLE"}, {"simulated": "yes"},
    {"check_completed_at": NOW - timedelta(seconds=1)},
    {"observed_at": NOW + timedelta(seconds=3)},
    {"price": Price(Decimal("1"), "INR", simulated=False)},
])
def test_invalid_results_cannot_be_constructed(changes):
    with pytest.raises(ValueError):
        result(**changes)


def test_result_is_immutable_and_cannot_be_relabelled_as_live():
    value = result()
    with pytest.raises(FrozenInstanceError):
        value.simulated = False
    assert replace(value, availability=Availability.UNAVAILABLE).successful
