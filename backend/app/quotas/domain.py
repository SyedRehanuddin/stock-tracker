"""Explicit operator-verified free windows; advertising never enables a budget."""
from dataclasses import dataclass
from datetime import UTC,datetime
from enum import StrEnum
from uuid import UUID


# Upper safety ceilings and standard product costs, not active entitlements.
PROVIDERS={'amazon-scraper-api':(5000,5),'clair':(200,1)}


@dataclass(frozen=True)
class FreeQuotaWindow:
    provider_id: str
    starts_at: datetime
    ends_at: datetime
    verified_at: datetime
    verified_until: datetime
    free_grant: int
    verified_remaining: int
    cap: int
    evidence_id: UUID
    entitlement_verified: bool
    boundary_verified: bool
    paid_spend_blocked: bool

    def __post_init__(self):
        if not isinstance(self.provider_id,str) or self.provider_id not in PROVIDERS:
            raise ValueError('Unsupported quota provider')
        if not isinstance(self.evidence_id,UUID):raise ValueError('Account verification reference required')
        if any(value is not True for value in (self.entitlement_verified,self.boundary_verified,self.paid_spend_blocked)):
            raise ValueError('Verified entitlement, boundary and paid-spend prohibition required')
        for name in ('starts_at','ends_at','verified_at','verified_until'):
            value=getattr(self,name)
            if not isinstance(value,datetime) or value.utcoffset() is None:
                raise ValueError('Explicit aware quota timestamps required')
            object.__setattr__(self,name,value.astimezone(UTC))
        ceiling,cost=PROVIDERS[self.provider_id]
        if (any(type(value) is not int for value in (self.free_grant,self.verified_remaining,self.cap))
                or not 0<self.verified_remaining<=self.free_grant<=ceiling
                or not cost<=self.cap<self.free_grant or self.cap>self.verified_remaining):
            raise ValueError('Conservative free-quota cap required')
        if not self.starts_at<=self.verified_at<self.verified_until<=self.ends_at:
            raise ValueError('Verified finite window and verification boundary required')

    @property
    def unit_cost(self):return PROVIDERS[self.provider_id][1]


class State(StrEnum):
    RESERVED='RESERVED'
    UNCERTAIN='UNCERTAIN'
    CHARGED='CHARGED'
    RELEASED='RELEASED'


@dataclass(frozen=True)
class Receipt:
    id: UUID
    window_id: UUID
    request_id: UUID
    provider_id: str
    units: int
    state: State
    replayed: bool=False
    billing_unit: str='LEGACY_UNITS'


@dataclass(frozen=True)
class Balance:
    window_id: UUID
    cap: int
    used: int
    remaining: int
    billing_unit: str='LEGACY_UNITS'
