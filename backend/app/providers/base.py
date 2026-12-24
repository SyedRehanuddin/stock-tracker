"""Small synchronous provider contract; no dependency on an API framework."""

from datetime import UTC, datetime
from typing import Callable, Protocol, runtime_checkable

from .models import OfferContext, ProductIdentity, StockResult

Clock = Callable[[], datetime]


def utc_now() -> datetime:
    return datetime.now(UTC)


@runtime_checkable
class StockProvider(Protocol):
    @property
    def provider_id(self) -> str: ...

    @property
    def simulated(self) -> bool: ...

    def check(
        self, identity: ProductIdentity, context: OfferContext = OfferContext(),
    ) -> StockResult:
        """Check exactly this product/context; never equate failure with no stock."""
        ...
