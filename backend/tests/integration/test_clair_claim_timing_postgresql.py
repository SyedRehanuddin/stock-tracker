"""Synthetic claim diagnostics only: no development job or provider execution."""
from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from backend.app.database import models as db
from backend.app.quotas.controls import ProviderExecutionControl, stop_execution
from backend.app.quotas.models import ProviderQuotaReservation
from backend.app.quotas.service import QuotaDenied
from backend.app.real_checks.models import RealCheckJob, RealCheckBeneficiary
from backend.app.real_checks.one_shot import expired_unsent_authorization
from backend.app.real_checks.one_shot_models import ClairOneShotAuthorization as Authorization
from backend.tests.integration.test_clair_free_preflight_postgresql import (
    free_shot, shot, amazon, watch, quota, consent, local_database_only,
)

pytestmark = pytest.mark.db_integration


def expiry(w, job):
    with Session(w.databases.application) as session:
        return session.get(Authorization, job).expires_at


def assert_unclaimed_and_unbilled(w, job):
    with Session(w.databases.application) as session:
        row = session.get(RealCheckJob, job)
        assert row.state == 'READY' and row.generation == 0
        assert row.claimed_at is row.claim_digest is row.lease_expires_at is None
        assert row.dispatch_intent_at is row.finished_at is row.sponsor_id is None
        assert session.get(Authorization, job).consented_at is not None
        assert session.scalar(select(func.count()).select_from(RealCheckBeneficiary)) == 0
        assert session.scalar(select(func.count()).select_from(ProviderQuotaReservation)) == 0
        assert session.scalar(select(func.count()).select_from(db.StockCheckAttempt)) == 0
        sub = session.get(db.UserSubscription, w.sub)
        assert sub.status == 'PAUSED' and sub.next_check_at == w.due


@pytest.mark.parametrize('remaining_us,accepted', [
    (90_000_001, True), (90_000_000, True), (89_999_999, False),
    (60_000_000, False), (0, False), (-1, False),
])
def test_claim_requires_full_lease_inside_existing_authorization(
    free_shot, monkeypatch, remaining_us, accepted,
):
    w = free_shot
    job = w.approve()
    consent(w, job)
    now = expiry(w, job) - timedelta(microseconds=remaining_us)
    monkeypatch.setattr(w.jobs, '_now', lambda session: now)
    claim = w.jobs.claim_one_shot(job, lease_seconds=90)
    assert (claim is not None) is accepted
    if not accepted:
        assert_unclaimed_and_unbilled(w, job)
    else:
        assert claim.expires_at == now + timedelta(seconds=90)
        with Session(w.databases.application) as session:
            assert session.get(RealCheckJob, job).generation == 1
            assert session.scalar(select(func.count()).select_from(ProviderQuotaReservation)) == 0


def test_prekey_lifetime_check_does_not_freeze_time_during_human_input(free_shot, monkeypatch):
    w = free_shot
    job = w.approve()
    consent(w, job)
    end = expiry(w, job)
    before_key_input = end - timedelta(seconds=121)
    assert before_key_input + timedelta(seconds=120) < end
    after_final_confirmation = before_key_input + timedelta(seconds=32)
    monkeypatch.setattr(w.jobs, '_now', lambda session: after_final_confirmation)
    assert w.jobs.claim_one_shot(job, lease_seconds=90) is None
    assert_unclaimed_and_unbilled(w, job)


@pytest.mark.parametrize('control_change', ['stop', 'revision'])
def test_active_time_control_failures_raise_instead_of_returning_no_claim(
    free_shot, monkeypatch, control_change,
):
    w = free_shot
    job = w.approve()
    consent(w, job)
    now = expiry(w, job) - timedelta(seconds=150)
    monkeypatch.setattr(w.jobs, '_now', lambda session: now)
    if control_change == 'stop':
        stop_execution(w.databases.migration_target, 'clair')
    else:
        with w.databases.migration.begin() as connection:
            connection.execute(update(ProviderExecutionControl).where(
                ProviderExecutionControl.provider_id == 'clair',
            ).values(revision=uuid4()))
    with pytest.raises(QuotaDenied, match='PROVIDER_STOPPED_OR_APPROVAL_MISSING'):
        w.jobs.claim_one_shot(job, lease_seconds=90)
    assert_unclaimed_and_unbilled(w, job)


def test_full_expiry_returns_none_before_consulting_current_emergency_stop(free_shot, monkeypatch):
    w = free_shot
    job = w.approve()
    consent(w, job)
    stop_execution(w.databases.migration_target, 'clair')
    monkeypatch.setattr(w.jobs, '_now', lambda session: expiry(w, job))
    assert w.jobs.claim_one_shot(job, lease_seconds=90) is None
    assert_unclaimed_and_unbilled(w, job)


def test_consented_generation_zero_cannot_use_unconsented_recovery_even_after_cancel(free_shot):
    w = free_shot
    job = w.approve()
    consent(w, job)
    after_expiry = expiry(w, job) + timedelta(seconds=1)
    with Session(w.databases.application) as session:
        before = session.get(Authorization, job).consented_at
        assert expired_unsent_authorization(
            session, session.get(RealCheckJob, job), after_expiry, state='READY',
        ) is None
    assert consent(w, job, enabled=False)['state'] == 'CANCELED'
    with Session(w.databases.application) as session:
        assert session.get(Authorization, job).consented_at == before
        assert expired_unsent_authorization(
            session, session.get(RealCheckJob, job), after_expiry,
        ) is None
