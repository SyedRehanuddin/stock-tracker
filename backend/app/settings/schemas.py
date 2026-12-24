"""Explicit public controls, distinct from contact proof and internal scheduler state."""
from datetime import datetime
from typing import Annotated,Literal
from uuid import UUID
from pydantic import BaseModel,ConfigDict,Field,model_validator

MIN_INTERVAL=60
MAX_INTERVAL=2147483647
PublicInterval=Annotated[int,Field(strict=True,ge=MIN_INTERVAL,le=MAX_INTERVAL)]


class PatchInput(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True,hide_input_in_errors=True)

    @model_validator(mode='after')
    def nonempty_nonnull(self):
        if not self.model_fields_set or any(getattr(self,key) is None for key in self.model_fields_set):
            raise ValueError('Provide supported non-null settings changes.')
        return self


class SettingsPatch(PatchInput):
    paused: bool | None=None
    notifications_enabled: bool | None=None
    email_enabled: bool | None=None
    telegram_enabled: bool | None=None
    notification_mode: Literal['CHANGE_ONLY'] | None=None
    default_check_interval_seconds: PublicInterval | None=None


class TrackingPatch(PatchInput):
    paused: bool | None=None
    interval_seconds: PublicInterval | None=None


class Capabilities(BaseModel):
    event_types: list[Literal['RESTOCK']]=Field(default_factory=lambda:['RESTOCK'])
    writable_notification_modes: list[Literal['CHANGE_ONLY']]=Field(default_factory=lambda:['CHANGE_ONLY'])
    every_check_supported: Literal[False]=False
    external_delivery_enabled: Literal[False]=False
    interval_min_seconds: int=MIN_INTERVAL
    interval_max_seconds: int=MAX_INTERVAL
    default_interval_scope: Literal['NEW_SUBSCRIPTIONS']='NEW_SUBSCRIPTIONS'


class SettingsResponse(BaseModel):
    paused: bool=False
    notifications_enabled: bool=True
    email_enabled: bool=True
    telegram_enabled: bool=False
    notification_mode: Literal['CHANGE_ONLY','EVERY_CHECK']='CHANGE_ONLY'
    default_check_interval_seconds: int=900
    capabilities: Capabilities=Field(default_factory=Capabilities)


class TrackingResponse(BaseModel):
    subscription_id: UUID
    status: Literal['ACTIVE','PAUSED']
    paused: bool
    interval_seconds: int
    next_check_at: datetime
