"""Actual restricted PostgreSQL quota/jobs; in-memory HTTPS responses only."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
import subprocess
import sys

import pytest
from sqlalchemy import delete, event, func, select, text, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from backend.app.database import models as db
from backend.app.providers.amazon.transport import HTTPResponse, OfflineFailure
from backend.app.real_checks.models import RealCheckJob
from backend.tests.integration.test_real_check_jobs_postgresql import work
from backend.tests.integration.test_provider_quotas_postgresql import quota
from backend.tests.integration.test_recurring_checks_postgresql import (
    recurring, ready, response, attempts, local_database_only,
)

pytestmark = pytest.mark.db_integration


@pytest.fixture
def clair_quota(quota):
    quota.provision(replace(quota.policy, provider_id='clair', free_grant=200, verified_remaining=200, cap=10))
    return quota


def execute(w, claim, raw):
    from backend.app.providers.amazon.clair_offline import OfflineClairHTTP
    from backend.app.real_checks.clair_offline import OfflineClairExecutor
    with OfflineClairExecutor(w.databases.app_target, OfflineClairHTTP([raw])) as executor:
        return asyncio.run(executor.run(claim))


def setup(w):
    values = ready(w, pin='700001', provider='clair')
    return values, w.jobs.claim_execution(lease_seconds=90)


@pytest.mark.parametrize('state', ['AVAILABLE', 'UNAVAILABLE'])
def test_clair_secure_pipeline_persists_shape_and_atomically_advances_due(recurring, clair_quota, state):
    w = recurring; (stream, _, _, subs, job), claim = setup(w)
    result = execute(w, claim, response(w, stream, state))
    assert result.status == 'PERSISTED'
    row = attempts(w)[0]
    assert row.real_job_id == job and row.stream_id == stream and row.availability == state
    assert row.provider_id == 'clair' and row.verified_pin == '700001' and not row.simulated
    assert row.observed_at <= row.check_completed_at
    if state == 'UNAVAILABLE': assert row.price_amount is None and row.price_currency is None
    else: assert row.price_amount == 4014 and row.price_currency == 'INR'
    assert clair_quota.ledger.reserve('clair', claim.request_id).state == 'CHARGED'
    with Session(w.databases.application) as session:
        assert session.get(db.UserSubscription, subs[0]).next_check_at > row.check_completed_at
        assert session.get(RealCheckJob, job).state == 'COMPLETED'
        assert session.scalar(select(func.count()).select_from(db.StockEvent)) == 0
        assert session.scalar(select(func.count()).select_from(db.NotificationOutbox)) == 0


@pytest.mark.parametrize('phase', ['decode', 'map'])
@pytest.mark.parametrize('state', ['AVAILABLE', 'UNAVAILABLE'])
def test_post_wire_deadline_persists_only_unknown_without_refund_or_replay(
        recurring, clair_quota, monkeypatch, phase, state):
    from backend.app.providers.amazon import secure_http
    from backend.app.real_checks import clair_offline as execution
    from backend.app.events.tracking_models import TrackingAlertDecision
    w = recurring; (stream, _, _, subs, job), claim = setup(w)
    clock = [1000.0]
    monkeypatch.setattr(secure_http, 'monotonic', lambda: clock[0])
    monkeypatch.setattr(execution, 'monotonic', lambda: clock[0], raising=False)
    name = 'decode_response' if phase == 'decode' else 'clair_result'
    original = getattr(execution, name)
    def overrun(*args, **kwargs):
        result = original(*args, **kwargs)
        clock[0] += 61
        return result
    monkeypatch.setattr(execution, name, overrun)
    assert execute(w, claim, response(w, stream, state)).status == 'PERSISTED'
    row = attempts(w)[0]
    assert row.stream_id == stream and row.availability == 'UNKNOWN' and row.error_code == 'TIMEOUT'
    assert row.price_amount is None and row.observed_at is None and row.verified_pin is None
    assert clair_quota.ledger.reserve('clair', claim.request_id).state == 'CHARGED'
    assert clair_quota.ledger.balance('clair').used == 1
    assert execute(w, claim, response(w, stream, state)).status == 'NOT_DISPATCHED'
    assert len(attempts(w)) == 1 and clair_quota.ledger.balance('clair').used == 1
    with Session(w.databases.application) as session:
        assert session.get(RealCheckJob, job).state == 'COMPLETED'
        assert session.get(db.UserSubscription, subs[0]).next_check_at > row.check_completed_at
        assert session.scalar(select(func.count()).select_from(TrackingAlertDecision).where(
            TrackingAlertDecision.kind != 'NO_ALERT')) == 0
        assert session.scalar(select(func.count()).select_from(db.StockEvent)) == 0
        assert session.scalar(select(func.count()).select_from(db.NotificationOutbox)) == 0


@pytest.mark.parametrize('status', [401, 403, 402, 429, 504])
def test_http_failure_records_only_unknown_and_blocks_replay(recurring, clair_quota, status):
    w = recurring; (stream, _, _, _, job), claim = setup(w)
    assert execute(w, claim, HTTPResponse(b'{}', status=status)).status == 'PERSISTED'
    assert attempts(w)[0].availability == 'UNKNOWN' and attempts(w)[0].price_amount is None
    assert clair_quota.ledger.reserve('clair', claim.request_id).state == 'UNCERTAIN'
    assert w.jobs.admit(stream) == job and w.jobs.claim_execution() is None
    assert execute(w, claim, response(w, stream)).status == 'NOT_DISPATCHED'
    assert clair_quota.ledger.balance('clair').used == 1


def test_insufficient_lease_never_reserves_or_dispatches(recurring, clair_quota):
    w = recurring; stream, _, _, _, _ = ready(w, pin='700001', provider='clair')
    claim = w.jobs.claim_execution()
    assert execute(w, claim, response(w, stream)).status == 'NOT_DISPATCHED'
    assert not attempts(w) and clair_quota.ledger.balance('clair').used == 0


@pytest.mark.parametrize('mutation', ['pause', 'disable', 'unsubscribe', 'expire'])
def test_authorization_and_fencing_revalidated_after_http(recurring, clair_quota, monkeypatch, mutation):
    from backend.app.providers.amazon.clair_offline import OfflineClairHTTP
    w = recurring; (stream, _, users, subs, _), claim = setup(w)
    original = OfflineClairHTTP._send_once
    async def send(self, *args):
        raw = await original(self, *args)
        if mutation == 'pause': w.mutate(update(db.UserSubscription).where(db.UserSubscription.id == subs[0]).values(status='PAUSED'))
        elif mutation == 'disable': w.mutate(update(db.User).where(db.User.id == users[0]).values(status='DISABLED'))
        elif mutation == 'unsubscribe': w.mutate(delete(db.UserSubscription).where(db.UserSubscription.id == subs[0]))
        else: w.expire(claim)
        return raw
    monkeypatch.setattr(OfflineClairHTTP, '_send_once', send)
    assert execute(w, claim, response(w, stream)).status == 'REJECTED'
    assert not attempts(w) and clair_quota.ledger.balance('clair').used == 1


def test_http_await_holds_no_account_product_job_or_quota_locks(recurring, clair_quota, monkeypatch):
    from backend.app.providers.amazon.clair_offline import OfflineClairHTTP
    w = recurring; (stream, product, users, _, _), claim = setup(w)
    original = OfflineClairHTTP._send_once
    async def send(self, *args):
        with w.databases.application.begin() as connection:
            connection.execute(text("SET LOCAL lock_timeout='250ms'"))
            for table, identifier in (('users', users[0]), ('products', product), ('real_check_jobs', claim.job_id)):
                connection.execute(text(f'SELECT id FROM stocktracker.{table} WHERE id=:id FOR UPDATE NOWAIT'), {'id':identifier})
        assert clair_quota.ledger.balance('clair').used == 1
        return await original(self, *args)
    monkeypatch.setattr(OfflineClairHTTP, '_send_once', send)
    assert execute(w, claim, response(w, stream)).status == 'PERSISTED'


def test_concurrent_same_claim_dispatches_once_and_persists_once(recurring, clair_quota):
    w = recurring; (stream, _, _, _, _), claim = setup(w); raw = response(w, stream)
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(lambda _: execute(w, claim, raw), range(3)))
    assert sum(r.status == 'PERSISTED' for r in results) == 1
    assert len(attempts(w)) == 1 and clair_quota.ledger.balance('clair').used == 1


def test_missing_entitlement_does_not_create_an_observation(recurring):
    w = recurring; (stream, _, _, _, _), claim = setup(w)
    assert execute(w, claim, response(w, stream)).status == 'NOT_DISPATCHED'
    assert not attempts(w)


def test_crash_after_committed_dispatch_is_not_replayed_or_refunded(recurring, clair_quota, monkeypatch):
    from backend.app.providers.amazon.clair_offline import OfflineClairHTTP
    w = recurring; (stream, _, _, _, _), claim = setup(w)
    async def crash(*args): raise SystemExit('OFFLINE_SYNTHETIC_CRASH')
    monkeypatch.setattr(OfflineClairHTTP, '_send_once', crash)
    with pytest.raises(SystemExit): execute(w, claim, response(w, stream))
    assert not attempts(w) and clair_quota.ledger.reserve('clair', claim.request_id).state == 'UNCERTAIN'
    w.expire(claim)
    assert w.jobs.recover()['reconcile'] == 1 and w.jobs.claim_execution() is None


@pytest.mark.parametrize('change', ['pin', 'missing_pin', 'asin', 'currency', 'stock', 'malformed'])
def test_bad_evidence_never_becomes_available_or_crosses_the_pin_stream(recurring, clair_quota, change):
    w = recurring; (stream, _, _, _, _), claim = setup(w)
    payload = json.loads(response(w, stream).body)
    if change == 'pin': payload['product']['delivery_location'] = 'Delhi 110001'
    elif change == 'missing_pin': payload['product'].pop('delivery_location')
    elif change == 'asin': payload['product']['asin'] = 'B0WRONG001'
    elif change == 'currency': payload['product']['currency'] = 'USD'
    elif change == 'stock': payload['product']['availability'] = 'Possibly in stock'
    raw = HTTPResponse(b'{invalid' if change == 'malformed' else json.dumps(payload).encode())
    assert execute(w, claim, raw).status == 'PERSISTED'
    row = attempts(w)[0]
    assert row.stream_id == stream and row.tracking_context == 'PIN:700001'
    assert row.availability == 'UNKNOWN' and row.price_amount is None and row.observed_at is None
    assert row.verified_pin is None and clair_quota.ledger.balance('clair').used == 1


def test_async_cancellation_does_not_fabricate_observation_or_release_debit(recurring, clair_quota, monkeypatch):
    from backend.app.providers.amazon import clair_offline
    from backend.app.real_checks.clair_offline import OfflineClairExecutor
    w = recurring; (stream, _, _, _, _), claim = setup(w)
    async def run():
        entered = asyncio.Event()
        async def blocking(self):
            entered.set()
            await asyncio.Event().wait()
            yield b'never'
        monkeypatch.setattr(clair_offline._Bytes, '__aiter__', blocking)
        with OfflineClairExecutor(w.databases.app_target, clair_offline.OfflineClairHTTP([response(w, stream)])) as executor:
            task = asyncio.create_task(executor.run(claim))
            await entered.wait(); task.cancel()
            with pytest.raises(asyncio.CancelledError): await task
    asyncio.run(run())
    assert not attempts(w) and clair_quota.ledger.reserve('clair', claim.request_id).state == 'UNCERTAIN'
    w.expire(claim)
    assert w.jobs.recover()['reconcile'] == 1


@pytest.mark.parametrize('phase', ['settlement', 'completion'])
def test_commit_failure_retains_debit_and_atomic_observation_state(recurring, clair_quota, monkeypatch, phase):
    from backend.app.providers.amazon.clair_offline import OfflineClairHTTP
    from backend.app.real_checks.clair_offline import OfflineClairExecutor
    from backend.app.real_checks.service import JobDenied
    w = recurring; (stream, _, _, subs, job), claim = setup(w)
    with OfflineClairExecutor(w.databases.app_target, OfflineClairHTTP([response(w, stream)])) as executor:
        engine = executor._ledger._engine if phase == 'settlement' else executor.jobs._engine
        def fail(connection): raise SQLAlchemyError('Synthetic commit failure')
        original = OfflineClairHTTP._send_once
        async def send(self, *args):
            result = await original(self, *args)
            event.listen(engine, 'commit', fail, once=True)
            return result
        monkeypatch.setattr(OfflineClairHTTP, '_send_once', send)
        try:
            if phase == 'completion':
                with pytest.raises(JobDenied): asyncio.run(executor.run(claim))
            else: assert asyncio.run(executor.run(claim)).status == 'PERSISTED'
        finally: event.remove(engine, 'commit', fail)
    if phase == 'completion':
        assert not attempts(w)
        with Session(w.databases.application) as session:
            assert session.get(RealCheckJob, job).state == 'INTENT'
            assert session.get(db.UserSubscription, subs[0]).next_check_at < session.scalar(select(func.now()))
        assert clair_quota.ledger.reserve('clair', claim.request_id).state == 'CHARGED'
    else:
        assert attempts(w)[0].availability == 'UNKNOWN' and attempts(w)[0].observed_at is None
        assert clair_quota.ledger.reserve('clair', claim.request_id).state == 'UNCERTAIN'


def test_new_safe_cycle_uses_fresh_request_identity_but_shared_owners_pay_once(recurring, clair_quota):
    w = recurring
    stream, _, users, subs, first = ready(w, pin='700001', provider='clair', owners=2)
    a = w.jobs.claim_execution(lease_seconds=90)
    assert execute(w, a, response(w, stream)).status == 'PERSISTED'
    with Session(w.databases.application) as session:
        assert all(session.get(db.UserSubscription, sub).next_check_at > session.scalar(select(func.now())) for sub in subs)
        assert sum(session.get(db.User, user).real_check_turn for user in users) == 1
    for sub in subs:
        w.mutate(update(db.UserSubscription).where(db.UserSubscription.id == sub).values(next_check_at=func.now()-text("interval '1 second'")))
    second = w.jobs.admit(stream); b = w.jobs.claim_execution(lease_seconds=90)
    assert first != second and a.request_id != b.request_id
    assert execute(w, b, response(w, stream, 'UNAVAILABLE')).status == 'PERSISTED'
    assert len(attempts(w)) == 2 and clair_quota.ledger.balance('clair').used == 2


def test_concurrent_clair_quota_cap_cannot_fabricate_denied_results(recurring, quota):
    w = recurring
    quota.provision(replace(quota.policy, provider_id='clair', free_grant=200, verified_remaining=200, cap=2))
    streams = [ready(w, pin='700001', provider='clair')[0] for _ in range(4)]
    claims = [w.jobs.claim_execution(lease_seconds=90) for _ in streams]
    raws = {stream: response(w, stream) for stream in streams}
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda c: execute(w, c, raws[c.stream_id]), claims))
    assert sum(r.status == 'PERSISTED' for r in results) == 2
    assert sum(r.status == 'NOT_DISPATCHED' for r in results) == 2
    assert len(attempts(w)) == 2 and quota.ledger.balance('clair').used == 2


def test_expiry_during_committed_quota_permission_prevents_http(recurring, clair_quota, monkeypatch):
    from backend.app.quotas.service import QuotaLedger
    from backend.app.providers.amazon.clair_offline import OfflineClairHTTP
    from backend.app.real_checks.clair_offline import OfflineClairExecutor
    w = recurring; (stream, _, _, _, _), claim = setup(w)
    original = QuotaLedger.begin_dispatch
    def permission(ledger, *args):
        result = original(ledger, *args)
        w.expire(claim)
        return result
    monkeypatch.setattr(QuotaLedger, 'begin_dispatch', permission)
    wire = OfflineClairHTTP([response(w, stream)])
    with OfflineClairExecutor(w.databases.app_target, wire) as executor:
        assert asyncio.run(executor.run(claim)).status == 'NOT_DISPATCHED'
    assert wire.remaining == 1 and not attempts(w)
    assert clair_quota.ledger.reserve('clair', claim.request_id).state == 'UNCERTAIN'


@pytest.mark.parametrize('phase', ['http', 'after_settlement', 'before_completion', 'after_completion'])
def test_process_termination_preserves_actual_clair_debit_and_atomicity(recurring, clair_quota, phase):
    w = recurring
    stream, _, _, subs, job = ready(w, pin='700001', provider='clair')
    raw = response(w, stream).body
    code = '''import asyncio, os, socket
import httpx2
from sqlalchemy import event
from backend.app.database import migrations as m
from backend.app.providers.amazon.clair_offline import OfflineClairHTTP
from backend.app.providers.amazon.transport import HTTPResponse
from backend.app.real_checks.clair_offline import OfflineClairExecutor
original_connect=socket.socket.connect
def connect(sock,address):
    assert isinstance(address,tuple) and address[0] in {'127.0.0.1','::1','localhost'}
    return original_connect(sock,address)
socket.socket.connect=connect
def native_denied(*args,**kw): raise AssertionError('Native HTTP forbidden')
httpx2.AsyncHTTPTransport=native_denied
target=m.load_target('test','application',env_file=m.ROOT/'.env')
with OfflineClairExecutor(target,OfflineClairHTTP([HTTPResponse(RAW)])) as executor:
    claim=executor.jobs.claim_execution(lease_seconds=90)
    original=OfflineClairHTTP._send_once
    async def send(self,*args):
        if PHASE=='http': os._exit(7)
        result=await original(self,*args)
        if PHASE=='before_completion': event.listen(executor.jobs._engine,'commit',lambda _:os._exit(7),once=True)
        return result
    OfflineClairHTTP._send_once=send
    settle=executor._ledger.settle
    def settled(*args,**kw):
        result=settle(*args,**kw)
        if PHASE=='after_settlement': os._exit(7)
        return result
    executor._ledger.settle=settled
    asyncio.run(executor.run(claim))
    os._exit(7 if PHASE=='after_completion' else 8)
'''
    code = 'RAW='+repr(raw)+'\nPHASE='+repr(phase)+'\n'+code
    child = subprocess.run([sys.executable, '-c', code], capture_output=True, timeout=40)
    assert child.returncode == 7, 'Synthetic child failed; private output withheld'
    with Session(w.databases.application) as session:
        row = session.get(RealCheckJob, job)
        request_id = row.request_id
        assert row.state == ('COMPLETED' if phase == 'after_completion' else 'INTENT')
        assert (session.get(db.UserSubscription, subs[0]).next_check_at > session.scalar(select(func.now()))) == (phase == 'after_completion')
    assert len(attempts(w)) == (1 if phase == 'after_completion' else 0)
    assert clair_quota.ledger.reserve('clair', request_id).state == ('UNCERTAIN' if phase == 'http' else 'CHARGED')
    if phase != 'after_completion':
        with w.databases.migration.begin() as connection:
            connection.execute(text("UPDATE stocktracker.real_check_jobs SET claimed_at=claimed_at-interval '1 hour', lease_expires_at=lease_expires_at-interval '1 hour', dispatch_intent_at=dispatch_intent_at-interval '1 hour' WHERE id=:id"), {'id':job})
        assert w.jobs.recover()['reconcile'] == 1 and w.jobs.claim_execution() is None
