"""Synthetic approvals, dedicated test DB and fixture-only HTTP; no live keys."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from uuid import uuid4

import pytest
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.orm import Session

from backend.app.database import models as db
from backend.app.quotas.controls import ExecutionApproval, ProviderExecutionControl, approve_execution, stop_execution
from backend.app.quotas.service import QuotaDenied
from backend.app.real_checks.models import RealCheckJob
from backend.app.real_checks.provider_execution import ClairProviderExecutor, ProviderChecks, PROVIDER_BASELINES
from backend.tests.integration.test_real_check_jobs_postgresql import work
from backend.tests.integration.test_provider_quotas_postgresql import quota
from backend.tests.integration.test_recurring_checks_postgresql import response, attempts, local_database_only

pytestmark = pytest.mark.db_integration


@pytest.fixture
def controlled(work, quota):
    w, q = work, quota
    policy = replace(q.policy, provider_id='clair', free_grant=200, verified_remaining=200, cap=20)
    window = q.provision(policy)
    try:
        revision = approve_execution(q.databases.migration_target, 'clair',
            ExecutionApproval(window, uuid4(), policy.verified_until, True, True))
        with ProviderChecks(w.databases.app_target) as jobs:
            w.jobs = jobs; w.quota = q; w.revision = revision
            yield w
    finally:
        with q.databases.migration.begin() as connection:
            connection.execute(delete(ProviderExecutionControl).where(ProviderExecutionControl.provider_id == 'clair'))


def ready(w):
    stream, product = w.stream(pin='700001', provider='clair', baseline=PROVIDER_BASELINES['clair'])
    user = w.owner(); sub = w.subscribe(user, product)
    identifier = w.jobs.admit(stream)
    return stream, user, sub, identifier, w.jobs.claim_execution(lease_seconds=90)


def execute(w, claim, raw):
    with ClairProviderExecutor.offline_fixture(w.databases.app_target, [raw]) as executor:
        return asyncio.run(executor.run(claim))


@pytest.mark.parametrize('state', ['AVAILABLE', 'UNAVAILABLE'])
def test_controlled_fixture_job_persists_separate_baseline_never_native_or_alert(controlled, state):
    w = controlled; stream, _, sub, job, claim = ready(w)
    assert execute(w, claim, response(w, stream, state)).status == 'PERSISTED'
    row = attempts(w)[0]
    assert row.availability == state and row.stream_id == stream and row.real_job_id == job
    assert row.observed_at <= row.check_completed_at and row.verified_pin == '700001'
    assert w.quota.ledger.reserve('clair', claim.request_id).state == 'CHARGED'
    with Session(w.databases.application) as session:
        saved = session.get(RealCheckJob, job)
        assert saved.kind == 'PROVIDER_EXECUTION' and saved.source_origin == 'OFFLINE_FIXTURE'
        assert session.get(db.ObservationStream, stream).baseline_version == PROVIDER_BASELINES['clair']
        assert session.get(db.UserSubscription, sub).next_check_at > row.check_completed_at
        assert session.scalar(select(func.count()).select_from(db.StockEvent)) == 0
        assert session.scalar(select(func.count()).select_from(db.NotificationOutbox)) == 0
    from backend.app.observations.price_history import matches_origin, EvidenceOrigin
    assert all(not matches_origin(row, 'PROVIDER_EXECUTION', origin) for origin in EvidenceOrigin)


def test_missing_or_stopped_control_does_not_dispatch_or_read_secret(controlled, monkeypatch):
    from backend.app.providers.amazon.production import ClairCredentialSource
    w = controlled; stream, _, _, _, claim = ready(w)
    def denied(*args): pytest.fail('Stopped provider read a credential')
    monkeypatch.setattr(ClairCredentialSource, 'resolve', denied)
    stop_execution(w.databases.migration_target, 'clair')
    assert execute(w, claim, response(w, stream)).status == 'NOT_DISPATCHED'
    assert not attempts(w) and w.quota.ledger.balance('clair').used == 0
    with w.databases.migration.begin() as connection:
        connection.execute(delete(ProviderExecutionControl))
    assert execute(w, claim, response(w, stream)).status == 'NOT_DISPATCHED'


def test_native_executor_cannot_activate_on_test_database(controlled, monkeypatch):
    from backend.app.providers.amazon.production import ClairProviderHTTP
    w = controlled; _, _, _, _, claim = ready(w)
    def denied(*args): pytest.fail('Test DB attempted native IO')
    monkeypatch.setattr(ClairProviderHTTP, '_client', denied)
    with ClairProviderExecutor(w.databases.app_target) as executor:
        assert asyncio.run(executor.run(claim)).status == 'NOT_DISPATCHED'
    assert not attempts(w) and w.quota.ledger.balance('clair').used == 0


def test_native_wire_itself_refuses_actual_test_bound_quota_before_secret(controlled, monkeypatch):
    from backend.app.providers.amazon.production import ClairProviderHTTP
    from backend.app.providers.amazon.transport import TransportFailure
    from backend.app.real_checks.provider_execution import _ProviderBoundQuota
    w = controlled; _, _, _, _, claim = ready(w)
    wire = ClairProviderHTTP()
    def denied(*args): pytest.fail('Native test boundary accessed a secret or client')
    monkeypatch.setattr(wire._credentials, 'resolve', denied)
    monkeypatch.setattr(wire, '_client', denied)
    bound = _ProviderBoundQuota(w.jobs, w.quota.ledger, claim)
    with pytest.raises(TransportFailure):
        asyncio.run(wire._perform(w.jobs.execution_request(claim), ledger=bound, claim=claim))
    assert not attempts(w) and w.quota.ledger.balance('clair').used == 0


def test_provider_bound_quota_rejects_different_job_and_ledger_targets(controlled, monkeypatch):
    from backend.app.real_checks.provider_execution import _ProviderBoundQuota
    w = controlled; _, _, _, _, claim = ready(w)
    with monkeypatch.context() as change:
        change.setattr(w.quota.ledger, '_target', replace(w.quota.ledger._target, name='dev'))
        with pytest.raises(ValueError, match='Matching'):
            _ProviderBoundQuota(w.jobs, w.quota.ledger, claim)
    assert w.quota.ledger.balance('clair').used == 0


def test_stop_during_http_rejects_completion_but_retains_charge(controlled, monkeypatch):
    from backend.app.providers.amazon.clair_offline import OfflineClairHTTP
    w = controlled; stream, _, _, _, claim = ready(w)
    original = OfflineClairHTTP._send_once
    async def stop(self, *args):
        raw = await original(self, *args)
        stop_execution(w.databases.migration_target, 'clair')
        return raw
    monkeypatch.setattr(OfflineClairHTTP, '_send_once', stop)
    assert execute(w, claim, response(w, stream)).status == 'REJECTED'
    assert not attempts(w) and w.quota.ledger.reserve('clair', claim.request_id).state == 'CHARGED'


@pytest.mark.parametrize('status', [401, 403, 402, 429, 504])
def test_uncertain_provider_reply_blocks_further_work_without_refund(controlled, status):
    from backend.app.providers.amazon.transport import HTTPResponse
    w = controlled; _, _, _, _, claim = ready(w)
    assert execute(w, claim, HTTPResponse(b'{}', status=status)).status == 'PERSISTED'
    assert attempts(w)[0].availability == 'UNKNOWN'
    assert w.quota.ledger.reserve('clair', claim.request_id).state == 'UNCERTAIN'
    with pytest.raises(QuotaDenied, match='RECONCILIATION'):
        w.quota.ledger.provider_preflight('clair')


def test_shared_worker_rate_limit_is_durable_across_ledger_instances(controlled):
    from backend.app.quotas.service import QuotaLedger
    w = controlled; ledger = w.quota.ledger
    keys = [uuid4() for _ in range(4)]
    for key in keys: ledger.reserve('clair', key)
    assert ledger.expected_provider_remaining('clair', w.revision) == 200
    def dispatch(key):
        try:
            with QuotaLedger(w.databases.app_target) as peer:
                return peer.begin_provider_dispatch('clair', key, w.revision)
        except QuotaDenied: return False
    with ThreadPoolExecutor(max_workers=4) as pool:
        permits = list(pool.map(dispatch, keys))
    assert sum(permits) == 1
    assert ledger.expected_provider_remaining('clair', w.revision) == 199
    sent = keys[permits.index(True)]
    ledger.settle('clair', sent, 'CHARGED')
    with pytest.raises(QuotaDenied, match='RATE_LIMIT'):
        ledger.begin_provider_dispatch('clair', keys[(permits.index(True)+1)%4], w.revision)
    assert ledger.balance('clair').used == 4


def test_application_cannot_enable_controls_or_relabel_job_provenance(controlled):
    w = controlled; _, _, _, job, _ = ready(w)
    for statement in [update(ProviderExecutionControl).values(enabled=True),
                      update(RealCheckJob).where(RealCheckJob.id == job).values(source_origin='NATIVE_HTTPS')]:
        with pytest.raises(ProgrammingError):
            with w.databases.application.begin() as connection: connection.execute(statement)


@pytest.mark.parametrize('mutation', ['pause', 'disable', 'expire'])
def test_current_authorization_and_lease_fence_remain_authoritative(controlled, monkeypatch, mutation):
    from backend.app.providers.amazon.clair_offline import OfflineClairHTTP
    w = controlled; stream, user, sub, _, claim = ready(w)
    original = OfflineClairHTTP._send_once
    async def change(self, *args):
        raw = await original(self, *args)
        if mutation == 'pause': w.mutate(update(db.UserSubscription).where(db.UserSubscription.id == sub).values(status='PAUSED'))
        elif mutation == 'disable': w.mutate(update(db.User).where(db.User.id == user).values(status='DISABLED'))
        else: w.expire(claim)
        return raw
    monkeypatch.setattr(OfflineClairHTTP, '_send_once', change)
    assert execute(w, claim, response(w, stream)).status == 'REJECTED'
    assert not attempts(w) and w.quota.ledger.balance('clair').used == 1


@pytest.mark.parametrize('phase', ['decode', 'map'])
def test_provider_path_uses_the_r7_processing_deadline(controlled, monkeypatch, phase):
    from backend.app.real_checks import clair_offline
    from backend.app.providers.amazon import secure_http
    w = controlled; stream, _, _, _, claim = ready(w)
    clock = [1000.0]
    monkeypatch.setattr(clair_offline, 'monotonic', lambda: clock[0])
    monkeypatch.setattr(secure_http, 'monotonic', lambda: clock[0])
    name = 'decode_response' if phase == 'decode' else 'clair_result'
    original = getattr(clair_offline, name)
    def slow(*args, **kwargs):
        value = original(*args, **kwargs); clock[0] += 61; return value
    monkeypatch.setattr(clair_offline, name, slow)
    assert execute(w, claim, response(w, stream)).status == 'PERSISTED'
    assert attempts(w)[0].availability == 'UNKNOWN' and attempts(w)[0].error_code == 'TIMEOUT'
    assert w.quota.ledger.reserve('clair', claim.request_id).state == 'CHARGED'


def test_rate_denial_before_a_new_attempt_does_not_reserve_more_units(controlled):
    w = controlled; stream, _, _, _, claim = ready(w)
    assert execute(w, claim, response(w, stream)).status == 'PERSISTED'
    other_stream, _, _, _, other_claim = ready(w)
    assert execute(w, other_claim, response(w, other_stream)).status == 'NOT_DISPATCHED'
    assert w.quota.ledger.balance('clair').used == 1 and len(attempts(w)) == 1


@pytest.mark.parametrize('change', ['expiry', 'revision'])
def test_expired_or_replaced_approval_fails_closed(controlled, change):
    w = controlled
    if change == 'expiry':
        with w.databases.migration.begin() as connection:
            connection.execute(text("UPDATE stocktracker.provider_execution_controls SET approved_at=approved_at-interval '2 hours', expires_at=clock_timestamp()-interval '1 second' WHERE provider_id='clair'"))
    with pytest.raises(QuotaDenied):
        w.quota.ledger.provider_preflight('clair', revision=uuid4() if change == 'revision' else w.revision)
    assert w.quota.ledger.balance('clair').used == 0


def test_completion_rollback_preserves_charged_debit_and_no_partial_evidence(controlled, monkeypatch):
    from backend.app.observations import tracking
    from backend.app.real_checks import recurring
    w = controlled; stream, _, _, job, claim = ready(w)
    original = recurring.save_observation
    def fail_after_insert(*args, **kwargs):
        original(*args, **kwargs)
        raise RuntimeError('OFFLINE_ROLLBACK_TEST')
    monkeypatch.setattr(recurring, 'save_observation', fail_after_insert)
    with pytest.raises(RuntimeError, match='OFFLINE_ROLLBACK_TEST'):
        execute(w, claim, response(w, stream))
    assert not attempts(w) and w.quota.ledger.reserve('clair', claim.request_id).state == 'CHARGED'
    with Session(w.databases.application) as session:
        assert session.get(RealCheckJob, job).state == 'INTENT'
    w.expire(claim)
    assert w.jobs.recover()['reconcile'] == 1
