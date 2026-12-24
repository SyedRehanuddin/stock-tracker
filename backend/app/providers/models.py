"""Immutable provider-neutral identities, observations and failure information."""

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
import re
from urllib.parse import urlsplit


class Availability(StrEnum):
    AVAILABLE = "AVAILABLE"
    UNAVAILABLE = "UNAVAILABLE"
    UNKNOWN = "UNKNOWN"


class ErrorCode(StrEnum):
    INVALID_IDENTIFIER = "INVALID_IDENTIFIER"
    UNSUPPORTED_IDENTIFIER = "UNSUPPORTED_IDENTIFIER"
    PRODUCT_NOT_FOUND = "PRODUCT_NOT_FOUND"
    TIMEOUT = "TIMEOUT"
    TEMPORARY_FAILURE = "TEMPORARY_FAILURE"
    INVALID_DATA = "INVALID_DATA"
    IDENTITY_MISMATCH = "IDENTITY_MISMATCH"
    UNKNOWN_AVAILABILITY = "UNKNOWN_AVAILABILITY"
    STALE_OBSERVATION = "STALE_OBSERVATION"


class ProductValidationError(ValueError):
    """The caller supplied a malformed identity, rather than a stock observation."""

    code = ErrorCode.INVALID_IDENTIFIER


def _text(value: str, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty string")
    return value.strip()


def utc_datetime(value: datetime, field: str) -> datetime:
    """Normalize an aware instant to UTC; never guess a naive timestamp's zone."""
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError(f"{field} must be a timezone-aware datetime")
    return value.astimezone(UTC)


@dataclass(frozen=True)
class ProductIdentity:
    namespace: str
    product_id: str

    def __post_init__(self) -> None:
        try:
            namespace = _text(self.namespace, "namespace").lower()
            identifier = _text(self.product_id, "product_id")
        except ValueError as exc:
            raise ProductValidationError(str(exc)) from exc
        object.__setattr__(self, "namespace", namespace)
        object.__setattr__(self, "product_id", identifier)


class TrackingMode(StrEnum):
    GENERAL = "GENERAL"
    PIN_SPECIFIC = "PIN_SPECIFIC"


def _pin(value: str) -> None:
    # Syntax only: neither an allocated PIN nor provider delivery support is proven.
    if not isinstance(value, str) or not re.fullmatch(r'[1-9][0-9]{5}', value):
        raise ValueError('An Indian PIN requires six ASCII digits and a nonzero first digit')


@dataclass(frozen=True)
class AmazonTrackingScope:
    """Requested Amazon.in scope; GENERAL never implies delivery to any PIN."""

    mode: TrackingMode
    pin: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.mode, TrackingMode):
            raise ValueError('An explicit tracking mode is required')
        if self.mode == TrackingMode.PIN_SPECIFIC:
            _pin(self.pin)
        elif self.pin is not None:
            raise ValueError('General tracking cannot select a PIN')


@dataclass(frozen=True)
class ComparisonContext:
    """Comparable source semantics, not a history processor or permission grant.

    verified_pin records delivery evidence asserted by a future validated adapter;
    construction alone does not verify a provider. Change baseline_version when
    source semantics change. Separate histories must also include identity/offer.
    """

    provider_id: str
    scope: AmazonTrackingScope
    verified_pin: str | None = None
    baseline_version: str = '1'

    def __post_init__(self) -> None:
        if not isinstance(self.scope, AmazonTrackingScope):
            raise ValueError('Comparison requires a typed Amazon scope')
        for field in ('provider_id', 'baseline_version'):
            value = getattr(self, field)
            if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,63}', value):
                raise ValueError('Comparison identifiers must be bounded opaque identifiers')
        if self.verified_pin is not None:
            _pin(self.verified_pin)
            if self.scope.mode != TrackingMode.PIN_SPECIFIC or self.verified_pin != self.scope.pin:
                raise ValueError('Delivery evidence must match the requested PIN-specific scope')

    @property
    def location_verified(self) -> bool:
        return self.verified_pin is not None


@dataclass(frozen=True)
class OfferContext:
    """Opaque provider-specific selectors; None is unspecified, never a wildcard."""

    seller_id: str | None = None
    delivery_region: str | None = None
    condition: str | None = None
    tracking: AmazonTrackingScope | None = None

    def __post_init__(self) -> None:
        for field in ("seller_id", "delivery_region", "condition"):
            value = getattr(self, field)
            if value is not None:
                object.__setattr__(self, field, _text(value, field))
        if self.tracking is not None:
            if not isinstance(self.tracking, AmazonTrackingScope) or self.delivery_region is not None:
                raise ValueError('Typed tracking scope cannot be combined with an opaque delivery region')


@dataclass(frozen=True)
class ProviderError:
    code: ErrorCode
    message: str
    retryable: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.code, ErrorCode) or not isinstance(self.retryable, bool):
            raise ValueError("Error code and retryable flag must have their declared types")
        object.__setattr__(self, "message", _text(self.message, "message"))


@dataclass(frozen=True)
class Price:
    amount: Decimal
    currency: str
    simulated: bool

    def __post_init__(self) -> None:
        if not isinstance(self.amount, Decimal) or not self.amount.is_finite() or self.amount < 0:
            raise ValueError("Price amount must be a finite, non-negative Decimal")
        if not isinstance(self.currency, str) or not re.fullmatch(r"[A-Z]{3}", self.currency):
            raise ValueError("Currency must be a three-letter uppercase code")
        if not isinstance(self.simulated, bool):
            raise ValueError("Price simulated flag must be a bool")


class ReferencePriceKind(StrEnum):
    MRP = 'MRP'
    LIST_PRICE = 'LIST_PRICE'


@dataclass(frozen=True)
class ReferencePrice:
    """Explicit INR reference evidence; never infer a current price or discount."""

    price: Price
    kind: ReferencePriceKind

    def __post_init__(self) -> None:
        if not isinstance(self.price, Price) or self.price.currency != 'INR':
            raise ValueError('Reference price requires a validated INR Price')
        if not isinstance(self.kind, ReferencePriceKind):
            raise ValueError('Reference price requires an explicit reference kind')


@dataclass(frozen=True)
class ProductImage:
    """Public raster URL metadata only; no fetch, DNS or image-use permission.

    Keep the initial allowlist narrow. Additional CDN hosts require explicit review.
    """

    url: str

    def __post_init__(self) -> None:
        if (not isinstance(self.url, str) or not 1 <= len(self.url) <= 2048
                or any(not 33 <= ord(char) <= 126 for char in self.url)):
            raise ValueError('Invalid product image URL')
        try:
            parsed = urlsplit(self.url)
            valid = (parsed.scheme == 'https' and parsed.netloc == 'm.media-amazon.com'
                and not parsed.query and not parsed.fragment
                and parsed.path.startswith('/images/')
                and re.fullmatch(r'[A-Za-z0-9/_.!~()*,-]+', parsed.path) is not None
                and not any(part in {'.', '..'} for part in parsed.path.split('/'))
                and parsed.path.lower().endswith(('.jpg', '.jpeg', '.png', '.webp', '.gif', '.avif')))
        except ValueError:
            valid = False
        if not valid:
            raise ValueError('Invalid product image URL')


@dataclass(frozen=True)
class CustomerRating:
    """Source rating out of five and ratings count, never a written review count."""

    value: Decimal | None = None
    ratings_count: int | None = None

    def __post_init__(self) -> None:
        if self.value is not None:
            if not isinstance(self.value, Decimal) or not self.value.is_finite() or not 0 <= self.value <= 5:
                raise ValueError('Rating must be a finite Decimal from zero to five')
        if self.ratings_count is not None:
            if type(self.ratings_count) is not int or self.ratings_count < 0:
                raise ValueError('Ratings count must be a non-negative integer')
        if (self.value is None and self.ratings_count is None
                or self.value is not None and self.ratings_count == 0):
            raise ValueError('Rating evidence cannot be empty or contradict a zero ratings count')


@dataclass(frozen=True)
class ProductMetadata:
    """Optional identity-matched metadata; StockResult.price remains current price."""

    image: ProductImage | None = None
    reference_price: ReferencePrice | None = None
    rating: CustomerRating | None = None

    def __post_init__(self) -> None:
        for field, expected in (('image', ProductImage), ('reference_price', ReferencePrice),
                                ('rating', CustomerRating)):
            value = getattr(self, field)
            if value is not None and not isinstance(value, expected):
                raise ValueError('Metadata requires validated optional domain models')


@dataclass(frozen=True)
class StockResult:
    identity: ProductIdentity
    context: OfferContext
    provider_id: str
    simulated: bool
    product_name: str | None
    availability: Availability
    check_started_at: datetime
    check_completed_at: datetime
    observed_at: datetime | None = None
    error: ProviderError | None = None
    price: Price | None = None
    comparison: ComparisonContext | None = None
    metadata: ProductMetadata | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.identity, ProductIdentity) or not isinstance(self.context, OfferContext):
            raise ValueError("Result requires a typed identity and offer context")
        object.__setattr__(self, "provider_id", _text(self.provider_id, "provider_id"))
        if not isinstance(self.simulated, bool) or not isinstance(self.availability, Availability):
            raise ValueError("Result simulation and availability must have their declared types")
        if self.product_name is not None:
            object.__setattr__(self, "product_name", _text(self.product_name, "product_name"))
        for field in ("check_started_at", "check_completed_at"):
            object.__setattr__(self, field, utc_datetime(getattr(self, field), field))
        if self.observed_at is not None:
            object.__setattr__(self, "observed_at", utc_datetime(self.observed_at, "observed_at"))
        if self.check_completed_at < self.check_started_at:
            raise ValueError("Check completion cannot precede its start")
        if self.observed_at is not None and self.observed_at > self.check_completed_at:
            raise ValueError("Source observation cannot follow check completion")
        if self.error is not None and not isinstance(self.error, ProviderError):
            raise ValueError("Result error must be ProviderError or None")
        if self.availability == Availability.UNKNOWN:
            if self.error is None or self.price is not None:
                raise ValueError("UNKNOWN needs an explanation and cannot carry a current price")
        elif self.error is not None or self.observed_at is None or self.product_name is None:
            raise ValueError("Known stock needs observed evidence/name and cannot carry an error")
        if self.price is not None:
            if not isinstance(self.price, Price) or self.price.simulated != self.simulated:
                raise ValueError("Result and price simulation flags must agree")
        if self.metadata is not None:
            if not isinstance(self.metadata, ProductMetadata):
                raise ValueError('Result metadata must be ProductMetadata')
            reference = self.metadata.reference_price
            if reference is not None:
                if reference.price.simulated != self.simulated or self.availability == Availability.UNKNOWN:
                    raise ValueError('Reference price must match simulation and requires known stock')
            if self.error is not None and self.error.code in {
                ErrorCode.IDENTITY_MISMATCH, ErrorCode.INVALID_DATA, ErrorCode.PRODUCT_NOT_FOUND,
            }:
                raise ValueError('Unvalidated product identity/data cannot carry metadata')
        if self.comparison is not None:
            if (not isinstance(self.comparison, ComparisonContext) or self.simulated
                    or self.identity.namespace != 'amazon-in'
                    or self.comparison.provider_id != self.provider_id
                    or self.comparison.scope != self.context.tracking):
                raise ValueError('Comparison evidence must match the real Amazon product request and provider')
        # A mock provider may still return its existing unsupported-identifier
        # UNKNOWN for an Amazon identity. Do not change that offline behavior.
        if self.identity.namespace == 'amazon-in' and not self.simulated:
            if (not re.fullmatch(r'[A-Z0-9]{10}', self.identity.product_id)
                    or self.context.tracking is None or self.comparison is None):
                raise ValueError('Real Amazon results require canonical ASIN and explicit comparison context')
            if (self.context.tracking.mode == TrackingMode.PIN_SPECIFIC
                    and self.availability != Availability.UNKNOWN and not self.comparison.location_verified):
                raise ValueError('Known PIN-specific stock requires matching verified delivery evidence')
            if self.price is not None and self.price.currency != 'INR':
                raise ValueError('Amazon India current prices must be INR')

    @property
    def comparison_key(self) -> tuple[ProductIdentity, OfferContext, str, str] | None:
        """Requested stream, not an instruction to compare or emit alerts.

        Verification is per-attempt evidence, not a partition: an unverified
        UNKNOWN must stay in its requested PIN stream so it can break adjacency.
        """
        if self.comparison is None:
            return None
        return self.identity, self.context, self.provider_id, self.comparison.baseline_version

    def validate_request(self, identity: ProductIdentity, context: OfferContext) -> None:
        """Reject wrong-source evidence; adapters must emit requested-identity UNKNOWN.

        Kept explicit so existing StockProvider.check implementations and mock
        behavior remain unchanged. No automatic reassignment or stock inference.
        """
        if self.identity != identity or self.context != context:
            raise ValueError('Result identity or offer context does not match the request')

    @property
    def successful(self) -> bool:
        """True for a valid clear observation, including unavailable stock."""
        return self.error is None
