"""Explicit ASA Free-credit snapshot; local permission is NOT a billing period."""
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

ASA_FREE_SNAPSHOT = 'ASA_FREE_SNAPSHOT'


@dataclass(frozen=True,kw_only=True)
class ASAFreeCreditSnapshot:
    verified_at: datetime
    expires_at: datetime
    free_grant: int
    available_credits: int
    evidence_id: UUID
    free_plan_verified: bool
    free_credits_verified: bool
    paid_spend_blocked: bool
    exhaustion_rejects_verified: bool
    source_use_verified: bool
    exclusive_account_verified: bool

    @property
    def provider_id(self):return 'amazon-scraper-api'
    @property
    def starts_at(self):return self.verified_at
    @property
    def verified_until(self):return self.expires_at

    def __post_init__(self):
        if (not isinstance(self.evidence_id,UUID) or any(v is not True for v in
                (self.free_plan_verified,self.free_credits_verified,self.paid_spend_blocked,
                 self.exhaustion_rejects_verified,self.source_use_verified,self.exclusive_account_verified))):
            raise ValueError('Verified Free credits, no paid route, exhaustion rejection and source/exclusive-use review required')
        for name in ('verified_at','expires_at'):
            value=getattr(self,name)
            if not isinstance(value,datetime) or value.utcoffset() is None:
                raise ValueError('Aware local snapshot permission timestamps required')
            object.__setattr__(self,name,value.astimezone(UTC))
        if (type(self.free_grant) is not int or type(self.available_credits) is not int
                or not 5<self.free_grant<=5000 or not 5<=self.available_credits<=self.free_grant
                or not self.verified_at<self.expires_at<=self.verified_at+timedelta(minutes=5)):
            raise ValueError('Fresh bounded five-credit Free-only snapshot required')

    def window_values(self):
        # Existing time columns represent local denial boundaries in this mode.
        # The explicit mode prevents interpreting them as provider reset evidence.
        return dict(provider_id=self.provider_id,billing_unit='LEGACY_UNITS',evidence_mode=ASA_FREE_SNAPSHOT,
            starts_at=self.verified_at,ends_at=self.expires_at,verified_at=self.verified_at,
            verified_until=self.expires_at,free_grant=self.free_grant,verified_remaining=self.available_credits,
            cap=5,unit_cost=5,evidence_id=self.evidence_id,entitlement_verified=True,
            boundary_verified=True,paid_spend_blocked=True)


@dataclass(frozen=True,kw_only=True)
class ASARetainedDebitSnapshot(ASAFreeCreditSnapshot):
    """One fresh request plus a retained five-credit uncertainty hold, no refund."""
    retained_job_id: UUID
    retained_debit_id: UUID
    stopped_revision: UUID

    def __post_init__(self):
        super().__post_init__()
        if (any(not isinstance(v,UUID) for v in
                (self.retained_job_id,self.retained_debit_id,self.stopped_revision))
                or self.available_credits<10):
            raise ValueError('Reviewed uncertain attempt, stopped revision and five-credit hold required')

    def window_values(self):
        return super().window_values() | dict(asa_retained_job_id=self.retained_job_id,
            asa_retained_debit_id=self.retained_debit_id,asa_stopped_revision=self.stopped_revision)
