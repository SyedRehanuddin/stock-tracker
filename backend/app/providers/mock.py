"""Offline fictional observations, scripted failures and independently advancing products."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
import re
from threading import Lock
from typing import Iterable

from .base import Clock, utc_now
from .models import (
    Availability, ErrorCode, OfferContext, Price, ProductIdentity,
    ProductValidationError, ProviderError, StockResult, _text, utc_datetime,
)

ORBIT_MOUSE = ProductIdentity("mock", "SIM-ORBIT-MOUSE")
NEBULA_KEYBOARD = ProductIdentity("mock", "SIM-NEBULA-KEYBOARD")
COMET_BEACON = ProductIdentity("mock", "SIM-COMET-BEACON")


def _supported(identity: ProductIdentity) -> bool:
    return identity.namespace == "mock" and bool(re.fullmatch(r"SIM-[A-Z0-9]+(?:-[A-Z0-9]+)*", identity.product_id))


@dataclass(frozen=True)
class MockStep:
    """One simulated response; malformed evidence can be scripted deliberately.

    An absolute observed_at takes precedence. Otherwise observation_age creates
    an explicitly synthetic source instant relative to check start. Set both
    to None for missing source time. Errors create no observation or real delay.
    """

    availability: Availability | None = Availability.UNKNOWN
    error: ProviderError | None = None
    observed_at: datetime | None = None
    observation_age: timedelta | None = timedelta(0)
    identity: ProductIdentity | None = None
    context: OfferContext | None = None
    price: Price | None = None


@dataclass(frozen=True)
class MockProduct:
    identity: ProductIdentity
    name: str
    steps: tuple[MockStep, ...]
    context: OfferContext = OfferContext()

    def __post_init__(self) -> None:
        if not isinstance(self.identity, ProductIdentity) or not _supported(self.identity):
            raise ValueError("Mock products require a mock namespace and SIM-prefixed identifier")
        if not isinstance(self.context, OfferContext):
            raise ValueError("Mock product context must be OfferContext")
        name = _text(self.name, "name")
        if not name.startswith("[SIMULATED] "):
            name = "[SIMULATED] " + name
        object.__setattr__(self, "name", name)
        try:
            steps = tuple(self.steps)
        except TypeError as exc:
            raise ValueError("Mock script must contain MockStep entries") from exc
        if not steps or not all(isinstance(step, MockStep) for step in steps):
            raise ValueError("Mock script must contain one or more MockStep entries")
        object.__setattr__(self, "steps", steps)


def _default_products() -> tuple[MockProduct, ...]:
    return (
        MockProduct(ORBIT_MOUSE, "Orbit Gaming Mouse", (
            MockStep(Availability.UNAVAILABLE),
            MockStep(Availability.UNAVAILABLE),
            MockStep(Availability.AVAILABLE, price=Price(Decimal("12.50"), "SIM", True)),
        )),
        MockProduct(NEBULA_KEYBOARD, "Nebula Gaming Keyboard", (
            MockStep(Availability.AVAILABLE),
            MockStep(error=ProviderError(ErrorCode.TEMPORARY_FAILURE, "Scripted provider failure", True)),
            MockStep(Availability.AVAILABLE),
        )),
        MockProduct(COMET_BEACON, "Comet Desk Beacon", (MockStep(Availability.UNKNOWN),)),
    )


class MockStockProvider:
    """Exact product/context scripts. Final steps repeat; instances share no cursors."""

    def __init__(
        self, products: Iterable[MockProduct] | None = None, *, clock: Clock = utc_now,
        max_observation_age: timedelta = timedelta(minutes=30),
    ) -> None:
        if not callable(clock):
            raise ValueError("clock must be callable")
        if not isinstance(max_observation_age, timedelta) or max_observation_age <= timedelta(0):
            raise ValueError("max_observation_age must be a positive timedelta")
        self._clock = clock
        self._max_observation_age = max_observation_age
        self._products: dict[tuple[ProductIdentity, OfferContext], MockProduct] = {}
        self._positions: dict[tuple[ProductIdentity, OfferContext], int] = {}
        self._lock = Lock()
        for product in _default_products() if products is None else products:
            if not isinstance(product, MockProduct):
                raise ValueError("products must contain MockProduct instances")
            key = (product.identity, product.context)
            if key in self._products:
                raise ValueError("Duplicate mock product/context")
            self._products[key] = product
            self._positions[key] = 0

    @property
    def provider_id(self) -> str:
        return "mock-stock"

    @property
    def simulated(self) -> bool:
        return True

    def check(
        self, identity: ProductIdentity, context: OfferContext = OfferContext(),
    ) -> StockResult:
        if not isinstance(identity, ProductIdentity):
            raise ProductValidationError("check requires ProductIdentity, not a raw identifier")
        if not isinstance(context, OfferContext):
            raise ValueError("check context must be OfferContext")
        started = utc_datetime(self._clock(), "clock")
        key = (identity, context)
        with self._lock:
            product = self._products.get(key)
            step = None
            if product is not None:
                position = self._positions[key]
                step = product.steps[position]
                self._positions[key] = min(position + 1, len(product.steps) - 1)
        completed = utc_datetime(self._clock(), "clock")
        if completed < started:
            raise ValueError("Injected clock moved backwards during a check")

        def result(
            state: Availability, observed: datetime | None = None,
            error: ProviderError | None = None, price: Price | None = None,
        ) -> StockResult:
            return StockResult(
                identity=identity, context=context, provider_id=self.provider_id,
                simulated=True, product_name=product.name if product else None,
                availability=state, check_started_at=started,
                check_completed_at=completed, observed_at=observed, error=error, price=price,
            )

        def failure(
            code: ErrorCode, message: str, retryable: bool = False,
            observed: datetime | None = None,
        ) -> StockResult:
            return result(Availability.UNKNOWN, observed,
                ProviderError(code, "[SIMULATED] " + message, retryable))

        if not _supported(identity):
            return failure(ErrorCode.UNSUPPORTED_IDENTIFIER, "Only mock SIM-prefixed identifiers are supported")
        if product is None or step is None:
            return failure(ErrorCode.PRODUCT_NOT_FOUND, "No scripted product for this exact identity/context")
        if step.identity is not None and step.identity != identity:
            return failure(ErrorCode.IDENTITY_MISMATCH, "Source product does not match request")
        if step.context is not None and step.context != context:
            return failure(ErrorCode.IDENTITY_MISMATCH, "Source offer/delivery context does not match request")
        if step.error is not None:
            if not isinstance(step.error, ProviderError):
                return failure(ErrorCode.INVALID_DATA, "Malformed source error")
            return failure(step.error.code, step.error.message, step.error.retryable)
        if not isinstance(step.availability, Availability):
            return failure(ErrorCode.INVALID_DATA, "Missing or invalid source availability")
        try:
            if step.observed_at is not None:
                observed = utc_datetime(step.observed_at, "source observation")
            elif isinstance(step.observation_age, timedelta) and step.observation_age >= timedelta(0):
                observed = started - step.observation_age
            else:
                return failure(ErrorCode.INVALID_DATA, "Missing or invalid source observation time")
        except (ValueError, OverflowError):
            return failure(ErrorCode.INVALID_DATA, "Invalid source observation timestamp")
        if observed > completed:
            return failure(ErrorCode.INVALID_DATA, "Source observation is in the future")
        if completed - observed > self._max_observation_age:
            return failure(ErrorCode.STALE_OBSERVATION, "Source observation is stale", observed=observed)
        if step.price is not None and (not isinstance(step.price, Price) or not step.price.simulated):
            return failure(ErrorCode.INVALID_DATA, "Mock source price must be explicitly simulated", observed=observed)
        if step.availability == Availability.UNKNOWN:
            return failure(ErrorCode.UNKNOWN_AVAILABILITY, "Source explicitly reports unknown availability", observed=observed)
        return result(step.availability, observed, price=step.price)
