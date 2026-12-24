"""Synthetic shared-account dollars on guarded local PostgreSQL only."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from uuid import uuid4

import pytest
from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import IntegrityError, ProgrammingError
from sqlalchemy.orm import Session

from backend.app.quotas.service import QuotaDenied, QuotaLedger
from backend.app.quotas.usd import ClairUSDWindow
from backend.tests.integration.test_provider_quotas_postgresql import quota
from backend.tests.integration.test_real_check_jobs_postgresql import work
from backend.tests.integration.test_recurring_checks_postgresql import response, attempts, local_database_only

pytestmark = pytest.mark.db_integration


def usd_policy(q, **changes):
    return ClairUSDWindow(**({name:getattr(q.policy,name) for name in
        ('starts_at','ends_at','verified_at','verified_until','entitlement_verified',
         'boundary_verified','paid_spend_blocked')} |
        dict(evidence_id=uuid4(),free_grant_usd='1',verified_remaining_usd='1',
             cap_usd='0.0345',request_cost_usd='0.0115') | changes))


def test_usd_reservation_retains_exact_fractional_cost_and_replay_identity(quota):
    q = quota; window = q.provision(usd_policy(q)); key = uuid4()
    row = q.ledger.reserve('clair',key)
    assert row.window_id == window and row.billing_unit == 'USD_MICROS' and row.units == 11500
    assert q.ledger.reserve('clair',key).id == row.id
    balance = q.ledger.balance('clair')
    assert (balance.cap,balance.used,balance.remaining,balance.billing_unit) == (34500,11500,23000,'USD_MICROS')
    assert q.ledger.begin_dispatch('clair',key) is True
    assert q.ledger.begin_dispatch('clair',key) is False
    assert q.ledger.settle('clair',key,'CHARGED').units == 11500
    assert q.ledger.settle('clair',key,'CHARGED').replayed


def test_concurrent_usd_reservations_cannot_overrun_dollar_cap(quota):
    q=quota; q.provision(usd_policy(q))
    def reserve(_):
        try:
            with QuotaLedger(q.databases.app_target) as peer: return peer.reserve('clair',uuid4())
        except QuotaDenied: return None
    with ThreadPoolExecutor(max_workers=6) as pool: rows=list(pool.map(reserve,range(8)))
    assert sum(row is not None for row in rows) == 3
    assert q.ledger.balance('clair').used == 34500 and q.ledger.balance('clair').remaining == 0


def test_usd_labels_are_immutable_and_cannot_be_mixed_with_credit_windows(quota):
    from backend.app.quotas.models import ProviderQuotaReservation as R, ProviderQuotaWindow as W
    q=quota; window=q.provision(usd_policy(q)); key=uuid4(); row=q.ledger.reserve('clair',key)
    with pytest.raises(ProgrammingError):
        with q.databases.application.begin() as c:
            c.execute(update(R).where(R.id==row.id).values(billing_unit='LEGACY_UNITS'))
    with pytest.raises(ProgrammingError):
        with q.databases.application.begin() as c:
            c.execute(update(W).where(W.id==window).values(billing_unit='LEGACY_UNITS'))
    with pytest.raises(IntegrityError):
        with Session(q.databases.application) as s,s.begin():
            s.add(R(provider_id='clair',window_id=window,units=11500,billing_unit='LEGACY_UNITS',
                request_id=uuid4(),state='RESERVED'))


def test_legacy_debit_values_are_not_reinterpreted_as_dollars(quota):
    from backend.app.quotas.domain import FreeQuotaWindow
    q=quota
    q.provision(replace(q.policy,provider_id='clair',free_grant=200,verified_remaining=200,cap=20))
    row=q.ledger.reserve('clair',uuid4())
    assert row.units == 1 and row.billing_unit == 'LEGACY_UNITS'
    assert q.ledger.balance('clair').billing_unit == 'LEGACY_UNITS'
    assert type(q.policy) is FreeQuotaWindow


@pytest.fixture
def controlled_usd(work, quota, request):
    from backend.app.quotas.controls import ExecutionApproval, ProviderExecutionControl, approve_execution
    from backend.app.real_checks.provider_execution import ProviderChecks
    w, q = work, quota
    policy = usd_policy(q,**getattr(request,'param',{}))
    window = q.provision(policy)
    try:
        revision = approve_execution(q.databases.migration_target, 'clair',
            ExecutionApproval(window, uuid4(), policy.verified_until, True, True))
        with ProviderChecks(w.databases.app_target) as jobs:
            w.jobs, w.quota, w.revision = jobs, q, revision
            yield w
    finally:
        with q.databases.migration.begin() as connection:
            connection.execute(delete(ProviderExecutionControl).where(ProviderExecutionControl.provider_id == 'clair'))


@pytest.fixture
def usd_wire(monkeypatch, local_database_only):
    """Exercise native billing checks over exact MockTransport, never native IO.

    This test-local bridge is not an application injection interface. The existing
    test-only executor still supplies bytes, fixture credentials and provenance.
    """
    from backend.app.providers.amazon.clair_offline import OfflineClairHTTP
    from backend.app.providers.amazon.production import ClairProviderHTTP
    headers = [('X-Balance-Remaining-USD','0.9885'), ('X-Request-Cost-USD','0.0115'),
               ('RateLimit-Limit','10'), ('RateLimit-Remaining','9')]
    perform, reply = OfflineClairHTTP._perform, OfflineClairHTTP._reply
    async def billing(self, request, *, ledger, claim, deadline=None):
        native = ClairProviderHTTP()
        native._bound = ledger
        self._valid_receipt = native._valid_receipt
        self._check_headers = native._check_headers
        return await perform(self, request, ledger=ledger, claim=claim, deadline=deadline)
    async def synthetic(self, request):
        import httpx2
        raw = await reply(self, request)
        raw.headers = httpx2.Headers(list(raw.headers.multi_items()) + headers)
        return raw
    monkeypatch.setattr(OfflineClairHTTP,'_perform',billing)
    monkeypatch.setattr(OfflineClairHTTP,'_reply',synthetic)
    yield headers


@pytest.mark.parametrize('availability', ['AVAILABLE','UNAVAILABLE'])
def test_usd_bound_fixture_persists_once_without_publishing_or_notifications(controlled_usd, usd_wire, availability):
    from backend.tests.integration.test_provider_execution_postgresql import ready, execute
    from backend.app.database import models as db
    from backend.app.real_checks.models import RealCheckJob
    from sqlalchemy import func
    w = controlled_usd
    stream, _, _, job, claim = ready(w)
    raw = response(w,stream,availability)
    assert execute(w,claim,raw).status == 'PERSISTED'
    rows = attempts(w)
    assert len(rows) == 1 and rows[0].availability == availability
    assert rows[0].simulated is False and rows[0].verified_pin == '700001'
    if availability == 'UNAVAILABLE': assert rows[0].price_amount is None
    else: assert rows[0].price_amount is not None
    debit = w.quota.ledger.reserve('clair',claim.request_id)
    assert debit.state == 'CHARGED' and debit.units == 11500 and debit.billing_unit == 'USD_MICROS'
    assert execute(w,claim,raw).status == 'NOT_DISPATCHED'
    assert len(attempts(w)) == 1 and w.quota.ledger.balance('clair').used == 11500
    with Session(w.databases.application) as s:
        assert s.get(RealCheckJob,job).source_origin == 'OFFLINE_FIXTURE'
        assert s.scalar(select(func.count()).select_from(db.StockEvent)) == 0
        assert s.scalar(select(func.count()).select_from(db.NotificationOutbox)) == 0


@pytest.mark.parametrize('fault', ['missing','duplicate','negative','precision','cost','other_api','higher_balance','legacy'])
def test_usd_diagnostic_conflict_retains_uncertain_debit_and_blocks_replay(controlled_usd, usd_wire, fault):
    from backend.tests.integration.test_provider_execution_postgresql import ready, execute
    w = controlled_usd
    stream, _, _, _, claim = ready(w)
    if fault == 'missing': usd_wire.pop(0)
    elif fault == 'duplicate': usd_wire.append(usd_wire[0])
    elif fault == 'negative': usd_wire[0] = (usd_wire[0][0],'-0.1')
    elif fault == 'precision': usd_wire[0] = (usd_wire[0][0],'0.9885001')
    elif fault == 'cost': usd_wire[1] = (usd_wire[1][0],'0.0114')
    elif fault == 'other_api': usd_wire[0] = (usd_wire[0][0],'0.98')
    elif fault == 'higher_balance': usd_wire[0] = (usd_wire[0][0],'1')
    else: usd_wire.append(('X-Credits-Remaining','199'))
    assert execute(w,claim,response(w,stream)).status == 'PERSISTED'
    assert len(attempts(w)) == 1 and attempts(w)[0].availability == 'UNKNOWN'
    debit = w.quota.ledger.reserve('clair',claim.request_id)
    assert debit.state == 'UNCERTAIN' and debit.units == 11500
    with pytest.raises(QuotaDenied,match='RECONCILIATION'):
        w.quota.ledger.provider_preflight('clair')
    assert execute(w,claim,response(w,stream)).status == 'NOT_DISPATCHED'
    assert w.quota.ledger.balance('clair').used == 11500


@pytest.mark.parametrize('controlled_usd', [dict(verified_remaining_usd='0.0115',cap_usd='0.0115')], indirect=True)
def test_exact_zero_dollar_balance_and_zero_rate_slots_are_valid(controlled_usd, usd_wire):
    from backend.tests.integration.test_provider_execution_postgresql import ready, execute
    w = controlled_usd
    usd_wire[0] = ('X-Balance-Remaining-USD','0')
    usd_wire[3] = ('RateLimit-Remaining','0')
    stream, _, _, _, claim = ready(w)
    assert execute(w,claim,response(w,stream)).status == 'PERSISTED'
    assert attempts(w)[0].availability == 'AVAILABLE'
    assert w.quota.ledger.balance('clair').remaining == 0
    assert w.quota.ledger.reserve('clair',claim.request_id).state == 'CHARGED'
    with pytest.raises(QuotaDenied): w.quota.ledger.reserve('clair',uuid4())


def test_usd_completed_charge_survives_observation_rollback(controlled_usd, usd_wire, monkeypatch):
    from backend.app.real_checks import recurring
    from backend.tests.integration.test_provider_execution_postgresql import ready, execute
    w = controlled_usd
    stream, _, _, _, claim = ready(w)
    original = recurring.save_observation
    def fail(*args, **kwargs):
        original(*args,**kwargs)
        raise RuntimeError('USD_FIXTURE_ROLLBACK')
    monkeypatch.setattr(recurring,'save_observation',fail)
    with pytest.raises(RuntimeError,match='USD_FIXTURE_ROLLBACK'):
        execute(w,claim,response(w,stream))
    assert not attempts(w)
    assert w.quota.ledger.reserve('clair',claim.request_id).state == 'CHARGED'
    assert w.quota.ledger.balance('clair').used == 11500
    w.expire(claim)
    assert w.jobs.recover()['reconcile'] == 1


@pytest.mark.parametrize('phase', ['decode','map'])
def test_usd_processing_deadline_keeps_completed_charge_without_false_stock(controlled_usd, usd_wire, monkeypatch, phase):
    from backend.app.real_checks import clair_offline
    from backend.app.providers.amazon import secure_http
    from backend.tests.integration.test_provider_execution_postgresql import ready, execute
    w = controlled_usd
    stream, _, _, _, claim = ready(w)
    clock = [1000.0]
    monkeypatch.setattr(clair_offline,'monotonic',lambda:clock[0])
    monkeypatch.setattr(secure_http,'monotonic',lambda:clock[0])
    name = 'decode_response' if phase == 'decode' else 'clair_result'
    original = getattr(clair_offline,name)
    def slow(*args, **kwargs):
        result = original(*args,**kwargs)
        clock[0] += 61
        return result
    monkeypatch.setattr(clair_offline,name,slow)
    assert execute(w,claim,response(w,stream)).status == 'PERSISTED'
    assert attempts(w)[0].availability == 'UNKNOWN' and attempts(w)[0].error_code == 'TIMEOUT'
    assert w.quota.ledger.reserve('clair',claim.request_id).state == 'CHARGED'


@pytest.mark.parametrize('failure', ['timeout',401,403,402,429,504])
def test_usd_uncertain_http_failure_never_refunds_or_retries(controlled_usd, usd_wire, failure):
    from backend.app.providers.amazon.transport import HTTPResponse, OfflineFailure
    from backend.tests.integration.test_provider_execution_postgresql import ready, execute
    w = controlled_usd
    _, _, _, _, claim = ready(w)
    raw = OfflineFailure.TIMEOUT if failure == 'timeout' else HTTPResponse(b'{}',status=failure)
    assert execute(w,claim,raw).status == 'PERSISTED'
    assert attempts(w)[0].availability == 'UNKNOWN'
    assert w.quota.ledger.reserve('clair',claim.request_id).state == 'UNCERTAIN'
    with pytest.raises(QuotaDenied,match='RECONCILIATION'):
        w.quota.ledger.provider_preflight('clair')
    assert w.quota.ledger.balance('clair').used == 11500
