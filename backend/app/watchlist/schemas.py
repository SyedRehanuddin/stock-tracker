"""Strict identities and personal labels; never accept client ownership."""
from datetime import datetime
import re
import unicodedata
from typing import Literal
from uuid import UUID
from pydantic import BaseModel,ConfigDict,Field,field_validator
from ..products.normalization import normalize_amazon_in_product
from ..providers.models import AmazonTrackingScope,TrackingMode


def normalize_label(value: str | None):
    if value is None:return None
    if any(unicodedata.category(c) in {'Cc','Cf','Cs'} for c in value):
        raise ValueError('Label must not contain control or formatting characters.')
    value=value.strip()
    if not 1 <= len(value) <= 120:
        raise ValueError('Label must contain 1 to 120 characters, or null to clear it.')
    return value


class StrictInput(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True,hide_input_in_errors=True)


class ContextInput(StrictInput):
    seller_id: str | None = Field(default=None,max_length=256)
    delivery_region: str | None = Field(default=None,max_length=256)
    condition: str | None = Field(default=None,max_length=64)


class LabelUpdate(StrictInput):
    label: str | None
    _normalize=field_validator('label')(normalize_label)


class AddEntry(StrictInput):
    namespace: Literal['mock']='mock'
    product_id: str = Field(max_length=256)
    context: ContextInput=Field(default_factory=ContextInput)
    label: str | None = None
    _normalize=field_validator('label')(normalize_label)

    @field_validator('product_id')
    @classmethod
    def mock_identifier(cls,value):
        if not re.fullmatch(r'SIM-[A-Z0-9]+(?:-[A-Z0-9]+)*',value):
            raise ValueError('A supported fictional product identifier is required.')
        return value


class AmazonEntry(StrictInput):
    input: str = Field(min_length=1,max_length=2048)
    country: Literal['in']
    pin: str = Field(min_length=6,max_length=6)
    label: str | None = None
    _normalize=field_validator('label')(normalize_label)

    @field_validator('input')
    @classmethod
    def identity(cls,value):
        return normalize_amazon_in_product(value).identity.product_id

    @field_validator('pin')
    @classmethod
    def delivery_pin(cls,value):
        AmazonTrackingScope(TrackingMode.PIN_SPECIFIC,value)
        return value


class CatalogItem(BaseModel):
    namespace: str
    product_id: str
    display_name: str
    context: ContextInput
    simulated: Literal[True]=True


class AmazonItem(BaseModel):
    namespace: Literal['amazon-in']='amazon-in'
    product_id: str = Field(pattern=r'^[A-Z0-9]{10}$')
    display_name: str
    context: ContextInput
    simulated: Literal[False]=False


class EntryResponse(BaseModel):
    subscription_id: UUID
    product: CatalogItem | AmazonItem
    label: str | None
    created_at: datetime


class WatchlistResponse(BaseModel):
    items: list[EntryResponse]
    capacity: int
