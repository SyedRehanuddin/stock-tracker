"""Clair account dollars: bounded exact micro-USD, never request credits.

Six decimal places is our explicit local precision limit, not a claim about
live header precision. Unsupported precision fails closed without rounding.
"""
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import re
from uuid import UUID

USD_MICROS = 'USD_MICROS'
LEGACY_UNITS = 'LEGACY_UNITS'
ONE_USD = 1000000
EXACT_ACCOUNT = 'EXACT_ACCOUNT'
FREE_SINGLE_ESTIMATE = 'FREE_SINGLE_ESTIMATE'
MAX_SINGLE_COST = 11500


def usd_micros(value):
    if (type(value) is not str or not 1 <= len(value) <= 8
            or re.fullmatch(r'[01](?:\.[0-9]{1,6})?', value, flags=re.ASCII) is None):
        raise ValueError('Bounded exact USD decimal string required')
    whole, _, fraction = value.partition('.')
    result = int(whole)*ONE_USD + int(fraction.ljust(6, '0'))
    if result > ONE_USD: raise ValueError('Free-account USD ceiling exceeded')
    return result


@dataclass(frozen=True)
class USDBilling:
    cost_micros: int
    remaining_micros: int
    window_id: UUID | None = None
    evidence_mode: str = EXACT_ACCOUNT

    def __post_init__(self):
        if (type(self.cost_micros) is not int or not 0 < self.cost_micros <= ONE_USD
                or type(self.remaining_micros) is not int or not 0 <= self.remaining_micros <= ONE_USD
                or (self.window_id is not None and not isinstance(self.window_id,UUID))
                or self.evidence_mode not in {EXACT_ACCOUNT, FREE_SINGLE_ESTIMATE}
                or (self.evidence_mode == FREE_SINGLE_ESTIMATE and
                    (self.cost_micros > MAX_SINGLE_COST or self.remaining_micros != ONE_USD-self.cost_micros))):
            raise ValueError('Validated fixed-point USD billing required')


@dataclass(frozen=True, kw_only=True)
class ClairUSDWindow:
    starts_at: datetime
    ends_at: datetime
    verified_at: datetime
    verified_until: datetime
    free_grant_usd: str
    verified_remaining_usd: str
    cap_usd: str
    request_cost_usd: str
    evidence_id: UUID
    entitlement_verified: bool
    boundary_verified: bool
    paid_spend_blocked: bool

    @property
    def provider_id(self): return 'clair'

    def __post_init__(self):
        if (not isinstance(self.evidence_id, UUID)
                or any(value is not True for value in (self.entitlement_verified,
                    self.boundary_verified, self.paid_spend_blocked))):
            raise ValueError('Verified free account and billing boundary required')
        for name in ('starts_at','ends_at','verified_at','verified_until'):
            value = getattr(self,name)
            if not isinstance(value,datetime) or value.utcoffset() is None:
                raise ValueError('Explicit aware USD window timestamps required')
            object.__setattr__(self,name,value.astimezone(UTC))
        grant, remaining, cap, cost = (usd_micros(getattr(self,name)) for name in
            ('free_grant_usd','verified_remaining_usd','cap_usd','request_cost_usd'))
        if (not 0 < cost <= cap < grant <= ONE_USD or not cap <= remaining <= grant
                or not self.starts_at <= self.verified_at < self.verified_until <= self.ends_at):
            raise ValueError('Conservative finite USD budget required')

    def window_values(self):
        return {'provider_id':'clair','billing_unit':USD_MICROS,
            **{name:getattr(self,name) for name in ('starts_at','ends_at','verified_at','verified_until',
                'evidence_id','entitlement_verified','boundary_verified','paid_spend_blocked')},
            **{target:usd_micros(getattr(self,source)) for target,source in
               (('free_grant','free_grant_usd'),('verified_remaining','verified_remaining_usd'),
                ('cap','cap_usd'),('unit_cost','request_cost_usd'))}}


@dataclass(frozen=True, kw_only=True)
class ClairFreeSingleRequest:
    """Operator-attested Free-only attempt; estimate is NOT guaranteed funds.

    Exhaustion must reject requests without paid usage. This local permission
    expires within ten minutes independently of the unknown provider reset.
    No account attestation, approval, reservation or dispatch happens here.
    """
    verified_at: datetime
    expires_at: datetime
    estimated_remaining_usd: str
    request_cost_usd: str
    evidence_id: UUID
    free_plan_verified: bool
    no_card_verified: bool
    exhaustion_stops_verified: bool

    @property
    def provider_id(self): return 'clair'

    @property
    def verified_until(self): return self.expires_at

    @property
    def starts_at(self): return self.verified_at

    def __post_init__(self):
        if (not isinstance(self.evidence_id, UUID) or any(v is not True for v in
                (self.free_plan_verified, self.no_card_verified, self.exhaustion_stops_verified))):
            raise ValueError('Verified Free/no-card exhaustion rejection required')
        for name in ('verified_at', 'expires_at'):
            value=getattr(self,name)
            if not isinstance(value,datetime) or value.utcoffset() is None:
                raise ValueError('Explicit aware local authorization timestamps required')
            object.__setattr__(self,name,value.astimezone(UTC))
        estimate, cost=usd_micros(self.estimated_remaining_usd),usd_micros(self.request_cost_usd)
        if (not 0 < cost <= MAX_SINGLE_COST or estimate < cost
                or not self.verified_at < self.expires_at <= self.verified_at+timedelta(minutes=10)):
            raise ValueError('Short-lived single-request Free-only authorization required')

    def window_values(self):
        # In this mode the existing remaining field is explicitly an ESTIMATE;
        # boundary_verified attests the local denial deadline, not provider reset.
        return dict(provider_id='clair', billing_unit=USD_MICROS, evidence_mode=FREE_SINGLE_ESTIMATE,
            starts_at=self.verified_at, ends_at=self.expires_at, verified_at=self.verified_at,
            verified_until=self.expires_at, free_grant=ONE_USD,
            verified_remaining=usd_micros(self.estimated_remaining_usd),
            cap=usd_micros(self.request_cost_usd), unit_cost=usd_micros(self.request_cost_usd),
            evidence_id=self.evidence_id, entitlement_verified=True,
            boundary_verified=True, paid_spend_blocked=True)


def validate_usd_headers(headers, expected):
    from ..providers.amazon.transport import TransportFailure
    if type(expected) is not USDBilling: raise TransportFailure()
    try:
        if headers.get_list('X-Credits-Remaining'): raise ValueError()
        def single(name):
            values = headers.get_list(name)
            if len(values) != 1: raise ValueError()
            return values[0]
        remaining = usd_micros(single('X-Balance-Remaining-USD'))
        cost = usd_micros(single('X-Request-Cost-USD'))
        rate = single('RateLimit-Limit')
        left = single('RateLimit-Remaining')
        balance_valid = (remaining == expected.remaining_micros if expected.evidence_mode == EXACT_ACCOUNT
                         else remaining <= expected.remaining_micros)
        if (cost != expected.cost_micros or not balance_valid
                or rate != '10' or re.fullmatch(r'(?:[0-9]|10)',left,flags=re.ASCII) is None):
            raise ValueError()
    except (AttributeError, TypeError, ValueError):
        raise TransportFailure() from None


def usd_receipt_valid(row, key, state, expected):
    from .domain import Receipt
    return (type(expected) is USDBilling and isinstance(expected.window_id,UUID)
        and type(row) is Receipt and isinstance(row.id,UUID) and isinstance(key,UUID)
        and row.window_id == expected.window_id
        and row.provider_id == 'clair' and row.request_id == key and row.billing_unit == USD_MICROS
        and type(row.units) is int and row.units == expected.cost_micros
        and row.state is state and type(row.replayed) is bool)
