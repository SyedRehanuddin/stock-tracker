"""Explicit allowlisted responses; no ORM serialization or private source blobs."""
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

from ..events.tracking_policy import DecisionKind
from ..observations.price_history import EvidenceOrigin, GapReason
from ..providers import Availability, ProductImage, ReferencePriceKind, TrackingMode
from ..observations.tracking import MAX_SEQUENCE


class Contract(BaseModel):
    model_config = ConfigDict(extra='forbid', hide_input_in_errors=True)


class Money(Contract):
    amount: Decimal = Field(ge=0, le=Decimal('1000000000000'), max_digits=19, decimal_places=6)
    currency: Literal['INR'] = 'INR'


class ScopeResponse(Contract):
    stream_id: UUID
    namespace: Literal['amazon-in'] = 'amazon-in'
    asin: str = Field(pattern=r'^[A-Z0-9]{10}$')
    provider_id: str = Field(min_length=1, max_length=128)
    mode: TrackingMode
    pin: str | None = Field(default=None, pattern=r'^[1-9][0-9]{5}$')
    offer_key: str = Field(pattern=r'^[a-f0-9]{64}$')
    baseline_version: str = Field(min_length=1, max_length=128)
    origin: EvidenceOrigin


class Preview(Contract):
    preview_only: Literal[True] = True
    live_verified: Literal[False] = False
    notice: Literal['Local saved-evidence preview. Not verified live Amazon tracking.'] = 'Local saved-evidence preview. Not verified live Amazon tracking.'


class ExtremaResponse(Contract):
    lowest: Money | None
    highest: Money | None
    price_count: int = Field(ge=0, le=500)
    observation_count: int = Field(ge=0, le=500)


class PointResponse(Contract):
    observation_id: UUID
    sequence: int = Field(ge=1, le=MAX_SEQUENCE)
    availability: Availability
    check_started_at: AwareDatetime
    check_completed_at: AwareDatetime
    observed_at: AwareDatetime | None
    price: Money | None
    gap_reason: GapReason | None


class HistoryResponse(Preview):
    scope: ScopeResponse
    items: list[PointResponse] = Field(max_length=100)
    extrema: ExtremaResponse
    snapshot_sequence: int = Field(ge=0, le=MAX_SEQUENCE)
    next_sequence: int | None = Field(ge=1, le=MAX_SEQUENCE)


class LatestResponse(PointResponse):
    current_price: Money | None
    reference_price: Money | None = None
    reference_price_kind: ReferencePriceKind | None = None
    discount_percentage: Decimal | None = Field(default=None, ge=0, le=100)
    image_url: str | None = Field(default=None, max_length=2048)
    rating: Decimal | None = Field(default=None, ge=0, le=5, max_digits=10, decimal_places=6)
    ratings_count: int | None = Field(default=None, ge=0, le=MAX_SEQUENCE)
    delivery_evidence_matches_pin: bool = False

    @field_validator('image_url')
    @classmethod
    def safe_image(cls, value):
        if value is not None:
            ProductImage(value)
        return value


class SummaryResponse(Preview):
    scope: ScopeResponse
    latest: LatestResponse | None
    extrema: ExtremaResponse
    snapshot_sequence: int = Field(ge=0, le=MAX_SEQUENCE)


class StreamsResponse(Preview):
    items: list[ScopeResponse] = Field(max_length=50)
    next_cursor: str | None = Field(max_length=1024)


class PreferencesResponse(Preview):
    scope: ScopeResponse
    configured: bool
    target_price: Money | None
    restock_enabled: bool
    baseline_sequence: int | None = Field(ge=0, le=MAX_SEQUENCE)


class DecisionResponse(Contract):
    id: UUID
    kind: DecisionKind
    triggering_sequence: int = Field(ge=1, le=MAX_SEQUENCE)
    previous_sequence: int | None = Field(ge=1, le=MAX_SEQUENCE)
    target_price: Money | None
    created_at: AwareDatetime
    origin: Literal['OFFLINE_FIXTURE'] = 'OFFLINE_FIXTURE'
    delivery_allowed: Literal[False] = False


class DecisionsResponse(Preview):
    scope: ScopeResponse
    items: list[DecisionResponse] = Field(max_length=100)
    snapshot_sequence: int = Field(ge=0, le=MAX_SEQUENCE)
    next_sequence: int | None = Field(ge=1, le=MAX_SEQUENCE)


class StreamCursor(Contract):
    version: Literal[1] = 1
    kind: Literal['tracking-streams'] = 'tracking-streams'
    product_id: UUID
    provider: str = Field(min_length=1, max_length=128)
    context: str = Field(min_length=1, max_length=32)
    offer: str = Field(pattern=r'^[a-f0-9]{64}$')
    baseline: str = Field(min_length=1, max_length=128)
