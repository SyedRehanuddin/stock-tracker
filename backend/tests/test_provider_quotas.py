"""Offline quota-policy validation; no account discovery or provider traffic."""
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

NOW = datetime(2026, 10, 20, tzinfo=UTC)


def policy(provider='amazon-scraper-api', **changes):
    from backend.app.quotas.domain import FreeQuotaWindow
    values = dict(provider_id=provider, starts_at=NOW-timedelta(hours=1),
        ends_at=NOW+timedelta(days=1), verified_at=NOW, verified_until=NOW+timedelta(hours=1),
        free_grant=5000 if provider=='amazon-scraper-api' else 200,
        verified_remaining=5000 if provider=='amazon-scraper-api' else 200,
        cap=4500 if provider=='amazon-scraper-api' else 180,
        evidence_id=uuid4(), entitlement_verified=True, boundary_verified=True, paid_spend_blocked=True)
    values.update(changes)
    return FreeQuotaWindow(**values)


@pytest.mark.parametrize('provider,cost,cap', [('amazon-scraper-api',5,4500),('clair',1,180)])
def test_explicit_conservative_caps_and_separate_cost_units(provider,cost,cap):
    value=policy(provider)
    assert value.unit_cost==cost and value.cap==cap


@pytest.mark.parametrize('changes', [
    {'provider_id':'unsupported'}, {'cap':5000}, {'cap':0}, {'cap':True},
    {'free_grant':5001}, {'verified_remaining':100,'cap':101},
    {'verified_remaining':5001}, {'entitlement_verified':False},
    {'boundary_verified':False}, {'paid_spend_blocked':False},
    {'paid_spend_blocked':'true'}, {'ends_at':None}, {'evidence_id':None},
    {'verified_until':NOW}, {'verified_until':NOW+timedelta(days=2)},
    {'verified_at':NOW-timedelta(days=1)}, {'starts_at':NOW.replace(tzinfo=None)},
])
def test_unverified_or_unsafe_quota_policy_is_rejected(changes):
    with pytest.raises(ValueError):policy(**changes)


def test_clair_advertising_does_not_supply_account_verification_or_renewal():
    with pytest.raises(ValueError):policy('clair',entitlement_verified=False)
    with pytest.raises(ValueError):policy('clair',boundary_verified=False)
    with pytest.raises(ValueError):policy('clair',cap=200)


def test_no_calendar_renewal_assumption():
    value=policy('clair',ends_at=NOW+timedelta(days=13,hours=7))
    assert value.ends_at==NOW+timedelta(days=13,hours=7)
