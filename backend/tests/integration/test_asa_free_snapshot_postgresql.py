"""Synthetic snapshot authorities only; no development writes or provider calls."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import delete,func,select,update
from sqlalchemy.exc import IntegrityError,ProgrammingError

from backend.app.quotas.asa_snapshot import ASAFreeCreditSnapshot,ASA_FREE_SNAPSHOT
from backend.app.quotas.models import ProviderQuotaWindow as W,ProviderQuotaReservation as R
from backend.app.quotas.service import QuotaDenied,QuotaLedger,provision_window
from backend.app.quotas.controls import ProviderExecutionControl
from backend.tests.integration.test_asa_native_postgresql import asa,raw,run
from backend.tests.integration.test_amazon_onboarding_postgresql import amazon
from backend.tests.integration.test_watchlist_postgresql import watch
from backend.tests.integration.test_provider_quotas_postgresql import quota
from backend.tests.integration.test_recurring_checks_postgresql import local_database_only,attempts

pytestmark=pytest.mark.db_integration


def policy(databases,**changes):
    with databases.application.connect() as c:now=c.scalar(select(func.clock_timestamp()))
    return ASAFreeCreditSnapshot(**(dict(verified_at=now,expires_at=now+timedelta(minutes=5),
        free_grant=5000,available_credits=4990,evidence_id=uuid4(),free_plan_verified=True,
        free_credits_verified=True,paid_spend_blocked=True,exhaustion_rejects_verified=True,
        source_use_verified=True,exclusive_account_verified=True)|changes))


@pytest.fixture
def snap(databases):
    p=policy(databases);window=provision_window(databases.migration_target,p)
    with QuotaLedger(databases.app_target) as ledger:
        try:yield SimpleNamespace(databases=databases,policy=p,window=window,ledger=ledger)
        finally:
            with databases.migration.begin() as c:
                c.execute(delete(R).where(R.window_id==window))
                c.execute(delete(W).where(W.id==window))


def test_snapshot_persists_local_mode_and_five_credit_budget(snap):
    s=snap
    with s.databases.application.connect() as c:
        row=c.execute(select(W.__table__).where(W.id==s.window)).mappings().one()
    assert row['evidence_mode']==ASA_FREE_SNAPSHOT and row['verified_remaining']==4990
    assert row['starts_at']==row['verified_at'] and row['ends_at']==row['verified_until']
    assert row['cap']==row['unit_cost']==5


@pytest.mark.parametrize('state',['RESERVED','RELEASED','CHARGED','UNCERTAIN'])
def test_any_attempt_consumes_snapshot_even_if_released_or_failed(snap,state):
    s=snap;key=uuid4();row=s.ledger.reserve('amazon-scraper-api',key)
    if state=='RELEASED':s.ledger.settle('amazon-scraper-api',key,state,not_sent=True)
    elif state in {'CHARGED','UNCERTAIN'}:
        assert s.ledger.begin_dispatch('amazon-scraper-api',key)
        s.ledger.settle('amazon-scraper-api',key,state)
    assert s.ledger.reserve('amazon-scraper-api',key).id==row.id
    assert s.ledger.reserve('amazon-scraper-api',key).state==state
    with pytest.raises(QuotaDenied,match='SINGLE_REQUEST_ALREADY_RESERVED'):
        s.ledger.reserve('amazon-scraper-api',uuid4())
    assert s.ledger.begin_dispatch('amazon-scraper-api',key) is (state=='RESERVED')


def test_concurrent_workers_cannot_reserve_second_attempt(snap):
    s=snap
    def reserve(_):
        try:
            with QuotaLedger(s.databases.app_target) as ledger:return ledger.reserve('amazon-scraper-api',uuid4())
        except QuotaDenied:return None
    with ThreadPoolExecutor(max_workers=5) as pool:rows=list(pool.map(reserve,range(8)))
    assert sum(r is not None for r in rows)==1 and s.ledger.balance('amazon-scraper-api').used==5


@pytest.mark.parametrize('seconds',[61,-1])
def test_old_or_future_snapshot_cannot_be_provisioned(databases,seconds):
    p=policy(databases);p=replace(p,verified_at=p.verified_at-timedelta(seconds=seconds),
        expires_at=p.expires_at-timedelta(seconds=seconds))
    with pytest.raises(QuotaDenied):provision_window(databases.migration_target,p)


@pytest.mark.parametrize('changes',[
    {'cap':10},{'unit_cost':10},{'billing_unit':'USD_MICROS'},
    {'provider_id':'clair'},{'paid_spend_blocked':False},
])
def test_database_rejects_expanded_or_paid_snapshot_contract(snap,changes):
    with pytest.raises(IntegrityError):
        with snap.databases.migration.begin() as c:
            c.execute(update(W).where(W.id==snap.window).values(**changes))


def test_application_cannot_forge_or_relabel_snapshot(snap):
    with pytest.raises(ProgrammingError):
        with snap.databases.application.begin() as c:
            c.execute(update(W).where(W.id==snap.window).values(evidence_mode='EXACT_ACCOUNT'))


def test_database_rejects_lengthening_local_snapshot_past_five_minutes(snap):
    expiry=snap.policy.verified_at+timedelta(minutes=5,microseconds=1)
    with pytest.raises(IntegrityError):
        with snap.databases.migration.begin() as c:
            c.execute(update(W).where(W.id==snap.window).values(ends_at=expiry,verified_until=expiry))


def test_expired_snapshot_cannot_reserve_or_dispatch(snap):
    s=snap;key=uuid4();s.ledger.reserve('amazon-scraper-api',key)
    with s.databases.migration.begin() as c:
        c.execute(update(W).where(W.id==s.window).values(
            starts_at=s.policy.verified_at-timedelta(hours=1),verified_at=s.policy.verified_at-timedelta(hours=1),
            ends_at=s.policy.expires_at-timedelta(hours=1),verified_until=s.policy.expires_at-timedelta(hours=1)))
    with pytest.raises(QuotaDenied):s.ledger.begin_dispatch('amazon-scraper-api',key)
    with pytest.raises(QuotaDenied):s.ledger.reserve('amazon-scraper-api',uuid4())


def test_asa_owner_consent_native_pipeline_accepts_only_verified_snapshot(asa):
    w=asa;p=policy(w.databases)
    # Fixture-only setup before any job/consent/debit exists. Production rows are
    # provisioned through the typed service, never rewritten like this fixture.
    with w.databases.migration.begin() as c:
        c.execute(update(W).where(W.id==w.quota.window).values(**p.window_values()))
        c.execute(update(ProviderExecutionControl).where(ProviderExecutionControl.provider_id=='amazon-scraper-api').values(expires_at=p.expires_at))
    job=w.approve(expires_at=p.expires_at);w.consent(job);claim=w.jobs.claim_one_shot(job)
    assert run(w,claim,raw(w)).status=='PERSISTED'
    assert attempts(w)[0].availability=='AVAILABLE'
    row=w.quota.ledger.reserve('amazon-scraper-api',claim.request_id)
    assert row.state=='CHARGED' and row.units==5
    assert run(w,claim,raw(w)).status=='NOT_DISPATCHED'
