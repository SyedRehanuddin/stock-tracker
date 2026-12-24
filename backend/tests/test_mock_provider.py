"""Test the provider contract through explicit observations and errors."""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
import os
from pathlib import Path
import socket
import subprocess
import sys
import textwrap

import pytest

from backend.app.providers import (
    Availability as A, COMET_BEACON, ErrorCode as E, MockProduct, MockStep,
    MockStockProvider, NEBULA_KEYBOARD, ORBIT_MOUSE, OfferContext, Price,
    ProductIdentity, ProductValidationError, ProviderError, StockProvider,
)

NOW = datetime(2026, 10, 17, 12, tzinfo=UTC)
TEST_ID = ProductIdentity("mock", "SIM-TEST-OBJECT")


@pytest.fixture(autouse=True)
def prohibit_provider_network(monkeypatch):
    def blocked(*args, **kwargs):
        raise AssertionError("Provider attempted network access")
    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket.socket, "connect_ex", blocked)
    monkeypatch.setattr(socket, "create_connection", blocked)
    monkeypatch.setattr(socket, "getaddrinfo", blocked)


def configured(*steps, context=OfferContext(), clock=lambda: NOW, **options):
    return MockStockProvider(
        [MockProduct(TEST_ID, "Fictional Test Object", tuple(steps), context)],
        clock=clock, **options,
    )


def test_mock_provider_initializes():
    provider = MockStockProvider(clock=lambda: NOW)
    assert isinstance(provider, StockProvider)
    assert provider.provider_id == "mock-stock"
    assert provider.simulated is True


@pytest.mark.parametrize("identity,state", [
    (ORBIT_MOUSE, A.UNAVAILABLE), (NEBULA_KEYBOARD, A.AVAILABLE), (COMET_BEACON, A.UNKNOWN),
])
def test_default_products_have_explicit_states_and_simulation_labels(identity, state):
    value = MockStockProvider(clock=lambda: NOW).check(identity)
    assert value.identity == identity
    assert value.availability == state
    assert value.simulated is True
    assert value.provider_id == "mock-stock"
    assert value.product_name.startswith("[SIMULATED] ")
    assert value.identity.namespace == "mock"
    assert value.identity.product_id.startswith("SIM-")
    assert value.successful == (state != A.UNKNOWN)


def test_default_scripts_repeat_final_step_and_keep_products_independent():
    provider = MockStockProvider(clock=lambda: NOW)
    mouse = []
    keyboard = []
    for _ in range(4):
        mouse.append(provider.check(ORBIT_MOUSE).availability)
        keyboard.append(provider.check(NEBULA_KEYBOARD).availability)
    assert mouse == [A.UNAVAILABLE, A.UNAVAILABLE, A.AVAILABLE, A.AVAILABLE]
    assert keyboard == [A.AVAILABLE, A.UNKNOWN, A.AVAILABLE, A.AVAILABLE]


def test_same_configuration_and_clock_give_identical_results():
    steps = (MockStep(A.UNAVAILABLE), MockStep(A.AVAILABLE), MockStep(error=ProviderError(E.TIMEOUT, "Timeout", True)))
    first, second = configured(*steps), configured(*steps)
    assert [first.check(TEST_ID) for _ in range(5)] == [second.check(TEST_ID) for _ in range(5)]


@pytest.mark.parametrize("code", [E.TIMEOUT, E.TEMPORARY_FAILURE])
def test_simulated_failures_are_unknown_without_an_invented_observation(code):
    provider = configured(MockStep(A.UNAVAILABLE, error=ProviderError(code, "Scripted failure", True)))
    value = provider.check(TEST_ID)
    assert value.availability == A.UNKNOWN
    assert value.error.code == code
    assert value.error.retryable is True
    assert value.observed_at is None
    assert value.price is None
    assert not value.successful


def test_an_unavailable_observation_is_a_success_with_no_error():
    value = configured(MockStep(A.UNAVAILABLE)).check(TEST_ID)
    assert value.availability == A.UNAVAILABLE
    assert value.error is None
    assert value.successful


def test_unknown_availability_has_its_own_reason():
    value = configured(MockStep(A.UNKNOWN)).check(TEST_ID)
    assert value.availability == A.UNKNOWN
    assert value.error.code == E.UNKNOWN_AVAILABILITY
    assert value.observed_at == NOW


@pytest.mark.parametrize("identity", [
    ProductIdentity("external", "FICTIONAL-EXTERNAL-ID"),
    ProductIdentity("mock", "BAD-ID"),
    ProductIdentity("mock", "sim-test-object"),
])
def test_unsupported_identifiers_are_not_missing_stock(identity):
    value = MockStockProvider(clock=lambda: NOW).check(identity)
    assert value.availability == A.UNKNOWN
    assert value.error.code == E.UNSUPPORTED_IDENTIFIER
    assert value.observed_at is None


def test_missing_product_is_not_unavailable_and_has_no_fabricated_metadata():
    provider = MockStockProvider([], clock=lambda: NOW)
    value = provider.check(ProductIdentity("mock", "SIM-NOT-IN-CATALOG"))
    assert value.availability == A.UNKNOWN
    assert value.error.code == E.PRODUCT_NOT_FOUND
    assert value.product_name is None
    assert value.observed_at is None


@pytest.mark.parametrize("value", [None, "", "SIM-TEST-OBJECT", 1])
def test_check_rejects_invalid_request_types_as_validation_failures(value):
    with pytest.raises(ProductValidationError) as error:
        MockStockProvider(clock=lambda: NOW).check(value)
    assert error.value.code == E.INVALID_IDENTIFIER


def test_exact_contexts_are_independent_and_never_used_as_wildcards():
    north = OfferContext(seller_id="SIM-A", delivery_region="SIM-NORTH", condition="new")
    south = OfferContext(seller_id="SIM-B", delivery_region="SIM-SOUTH", condition="new")
    provider = MockStockProvider([
        MockProduct(TEST_ID, "Fictional Object", (MockStep(A.UNAVAILABLE), MockStep(A.AVAILABLE)), north),
        MockProduct(TEST_ID, "Fictional Object", (MockStep(A.AVAILABLE),), south),
    ], clock=lambda: NOW)
    assert provider.check(TEST_ID, north).availability == A.UNAVAILABLE
    assert provider.check(TEST_ID, south).availability == A.AVAILABLE
    assert provider.check(TEST_ID).error.code == E.PRODUCT_NOT_FOUND
    assert provider.check(TEST_ID, north).availability == A.AVAILABLE


@pytest.mark.parametrize("field,override", [
    ("identity", ProductIdentity("mock", "SIM-WRONG-OBJECT")),
    ("context", OfferContext(seller_id="SIM-WRONG-SELLER")),
])
def test_mismatched_evidence_is_rejected_without_changing_requested_identity(field, override):
    value = configured(MockStep(A.AVAILABLE, **{field: override})).check(TEST_ID)
    assert value.identity == TEST_ID
    assert value.context == OfferContext()
    assert value.availability == A.UNKNOWN
    assert value.error.code == E.IDENTITY_MISMATCH


@pytest.mark.parametrize("step", [
    MockStep(None), MockStep("corrupted-state"),
    MockStep(A.AVAILABLE, observed_at=NOW.replace(tzinfo=None)),
    MockStep(A.AVAILABLE, observed_at=NOW + timedelta(seconds=1)),
    MockStep(A.AVAILABLE, observation_age=None),
    MockStep(A.AVAILABLE, observation_age=timedelta(seconds=-1)),
    MockStep(A.AVAILABLE, price=Price(Decimal("12"), "INR", simulated=False)),
])
def test_invalid_or_incomplete_source_data_returns_unknown(step):
    value = configured(step).check(TEST_ID)
    assert value.availability == A.UNKNOWN
    assert value.error.code == E.INVALID_DATA
    assert value.price is None
    assert not value.successful


def test_missing_observation_time_is_not_filled_with_completion_time():
    value = configured(MockStep(A.AVAILABLE, observation_age=None)).check(TEST_ID)
    assert value.observed_at is None
    assert value.check_completed_at == NOW


def test_source_observation_age_and_completion_are_distinct():
    instants = iter([NOW, NOW + timedelta(seconds=3)])
    value = configured(MockStep(A.AVAILABLE, observation_age=timedelta(seconds=7)), clock=lambda: next(instants)).check(TEST_ID)
    assert value.observed_at == NOW - timedelta(seconds=7)
    assert value.check_started_at == NOW
    assert value.check_completed_at == NOW + timedelta(seconds=3)


def test_absolute_source_time_is_preserved_and_normalized_to_utc():
    source_time = (NOW - timedelta(minutes=5)).astimezone(timezone(timedelta(hours=5, minutes=30)))
    value = configured(MockStep(A.AVAILABLE, observed_at=source_time)).check(TEST_ID)
    assert value.observed_at == NOW - timedelta(minutes=5)
    assert value.observed_at.tzinfo is UTC


@pytest.mark.parametrize("age,state,code", [
    (timedelta(minutes=30), A.AVAILABLE, None),
    (timedelta(minutes=30, microseconds=1), A.UNKNOWN, E.STALE_OBSERVATION),
])
def test_stale_threshold_is_explicit_and_does_not_freshen_old_data(age, state, code):
    value = configured(MockStep(A.AVAILABLE, observed_at=NOW-age)).check(TEST_ID)
    assert value.availability == state
    assert value.observed_at == NOW-age
    assert (value.error.code if value.error else None) == code


def test_custom_freshness_budget_is_used():
    value = configured(MockStep(A.UNAVAILABLE, observation_age=timedelta(minutes=2)), max_observation_age=timedelta(minutes=1)).check(TEST_ID)
    assert value.availability == A.UNKNOWN
    assert value.error.code == E.STALE_OBSERVATION


def test_completion_time_counts_when_deciding_freshness():
    times = iter([NOW, NOW+timedelta(seconds=2)])
    value = configured(MockStep(A.AVAILABLE, observed_at=NOW-timedelta(minutes=30)), clock=lambda: next(times)).check(TEST_ID)
    assert value.error.code == E.STALE_OBSERVATION


def test_repeated_absolute_observation_eventually_becomes_stale():
    current = [NOW]
    provider = configured(MockStep(A.AVAILABLE, observed_at=NOW), clock=lambda: current[0])
    assert provider.check(TEST_ID).availability == A.AVAILABLE
    current[0] += timedelta(minutes=31)
    value = provider.check(TEST_ID)
    assert value.error.code == E.STALE_OBSERVATION
    assert value.observed_at == NOW


def test_optional_simulated_price_is_visible_only_on_valid_known_observation():
    price = Price(Decimal("12.50"), "SIM", simulated=True)
    provider = configured(MockStep(A.AVAILABLE, price=price), MockStep(A.UNKNOWN, price=price))
    value = provider.check(TEST_ID)
    assert value.price == price
    assert value.price.simulated and value.simulated
    assert provider.check(TEST_ID).price is None


def test_catalog_is_copied_and_scripts_are_immutable_snapshots():
    steps = [MockStep(A.UNAVAILABLE), MockStep(A.AVAILABLE)]
    product = MockProduct(TEST_ID, "Fictional Object", steps)
    products = [product]
    provider = MockStockProvider(products, clock=lambda: NOW)
    steps.clear()
    products.clear()
    assert provider.check(TEST_ID).availability == A.UNAVAILABLE
    assert provider.check(TEST_ID).availability == A.AVAILABLE


def test_concurrent_calls_consume_each_script_step_once():
    provider = configured(MockStep(A.UNAVAILABLE), MockStep(A.AVAILABLE), MockStep(A.UNAVAILABLE), MockStep(A.AVAILABLE))
    with ThreadPoolExecutor(max_workers=4) as executor:
        results = list(executor.map(lambda _: provider.check(TEST_ID).availability, range(20)))
    assert Counter(results) == {A.UNAVAILABLE: 2, A.AVAILABLE: 18}


@pytest.mark.parametrize("products", [
    [MockProduct(TEST_ID, "First", (MockStep(A.AVAILABLE),)), MockProduct(TEST_ID, "Duplicate", (MockStep(A.UNAVAILABLE),))],
])
def test_duplicate_product_context_configuration_is_rejected(products):
    with pytest.raises(ValueError):
        MockStockProvider(products)


@pytest.mark.parametrize("options", [{"clock": None}, {"max_observation_age": timedelta(0)},
    {"max_observation_age": timedelta(seconds=-1)}, {"max_observation_age": "30 minutes"}])
def test_invalid_provider_configuration_fails_early(options):
    with pytest.raises(ValueError):
        MockStockProvider(**options)


@pytest.mark.parametrize("steps", [(), ("invalid-step",)])
def test_empty_or_invalid_scripts_are_rejected(steps):
    with pytest.raises(ValueError):
        MockProduct(TEST_ID, "Fictional Object", steps)


def test_naive_or_backwards_injected_clock_is_configuration_error():
    with pytest.raises(ValueError):
        configured(MockStep(A.AVAILABLE), clock=lambda: NOW.replace(tzinfo=None)).check(TEST_ID)
    times = iter([NOW, NOW-timedelta(seconds=1)])
    with pytest.raises(ValueError):
        configured(MockStep(A.AVAILABLE), clock=lambda: next(times)).check(TEST_ID)


def test_independent_instances_do_not_share_cursors():
    first, second = MockStockProvider(clock=lambda: NOW), MockStockProvider(clock=lambda: NOW)
    for _ in range(3):
        first.check(ORBIT_MOUSE)
    assert first.check(ORBIT_MOUSE).availability == A.AVAILABLE
    assert second.check(ORBIT_MOUSE).availability == A.UNAVAILABLE


def test_provider_runs_with_standard_library_only_no_credentials_or_sockets():
    root = Path(__file__).resolve().parents[2]
    code = "import sys; sys.path.insert(0, " + repr(str(root)) + ")\n" + textwrap.dedent("""\
        from datetime import UTC, datetime
        import socket
        from unittest.mock import patch

        def denied(*args, **kwargs):
            raise AssertionError("Network access attempted")

        with patch("socket.socket", denied), patch("socket.create_connection", denied), patch("socket.getaddrinfo", denied):
            from backend.app.providers import MockStockProvider, ORBIT_MOUSE, Availability
            provider = MockStockProvider(clock=lambda: datetime(2026,10,17,12,tzinfo=UTC))
            assert [provider.check(ORBIT_MOUSE).availability for _ in range(3)] == [Availability.UNAVAILABLE,Availability.UNAVAILABLE,Availability.AVAILABLE]
        assert not {"fastapi", "pydantic", "redis", "psycopg", "psycopg2", "requests", "httpx2", "telegram"} & sys.modules.keys()
        print("Offline provider works with standard library only")
        """)
    environment = {key:value for key,value in os.environ.items() if key.upper() in {"SYSTEMROOT","WINDIR","PATH","TEMP","TMP"}}
    process = subprocess.run([sys.executable, "-I", "-S", "-B", "-c", code], cwd=root,
        env=environment,capture_output=True,text=True,timeout=20)
    assert process.returncode == 0, process.stdout+process.stderr
    assert "Offline provider works with standard library only" in process.stdout
