"""Synthetic provider fixtures through actual guarded quota/job/observation SQL."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
import json
from pathlib import Path
import socket
import subprocess
import sys
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import delete, event, func, select, text, update
from sqlalchemy.exc import SQLAlchemyError, ProgrammingError, IntegrityError
from sqlalchemy.orm import Session

from backend.app.database import models as db
from backend.app.providers import Availability
from backend.app.providers.amazon.transport import HTTPResponse, OfflineFailure, OfflineTransport
from backend.tests.integration.test_real_check_jobs_postgresql import work
from backend.tests.integration.test_provider_quotas_postgresql import quota

pytestmark = pytest.mark.db_integration
FIXTURES = Path(__file__).parents[1] / 'fixtures' / 'amazon'


@pytest.fixture(autouse=True)
def local_database_only(monkeypatch):
    original = socket.socket.connect
    def connect(sock, address):
        if not isinstance(address, tuple) or address[0] not in {'127.0.0.1', '::1', 'localhost'}:
            pytest.fail('Offline recurring test attempted an external socket')
        return original(sock, address)
    monkeypatch.setattr(socket.socket, 'connect', connect)


@pytest.fixture
def recurring(work):
    from backend.app.real_checks.recurring import RecurringChecks
    with RecurringChecks(work.databases.app_target) as jobs:
        work.jobs = jobs
        yield work


def ready(w, *, pin=None, provider='amazon-scraper-api', owners=1):
    stream, product = w.stream(pin=pin, provider=provider)
    users = [w.owner() for _ in range(owners)]
    subscriptions = [w.subscribe(user, product) for user in users]
    job = w.jobs.admit(stream)
    return stream, product, users, subscriptions, job


def response(w, stream, state='AVAILABLE'):
    with Session(w.databases.application) as session:
        value = session.get(db.ObservationStream, stream)
        prefix = 'asa' if value.provider_id == 'amazon-scraper-api' else 'clair'
        asin = value.external_id
    payload = json.loads((FIXTURES / f'{prefix}_{state.lower()}.json').read_text(encoding='utf-8'))
    if prefix == 'asa': payload['asin'] = asin
    else:
        payload['query']['asin'] = payload['product']['asin'] = asin
    return HTTPResponse(json.dumps(payload).encode())


def execute(w, claim, *responses):
    from backend.app.real_checks.execution import OfflineCheckExecutor
    with OfflineCheckExecutor(w.databases.app_target, OfflineTransport(responses)) as executor:
        return executor.run(claim)


def attempts(w):
    with Session(w.databases.application) as session:
        return session.scalars(select(db.StockCheckAttempt).order_by(db.StockCheckAttempt.stream_sequence)).all()


@pytest.mark.parametrize('state', ['AVAILABLE', 'UNAVAILABLE'])
@pytest.mark.parametrize('provider,pin', [('amazon-scraper-api', None), ('clair', '700001')])
def test_offline_adapter_persists_validated_shape_and_advances_due_atomically(recurring, quota, state, provider, pin):
    w = recurring
    if provider == 'clair':
        quota.provision(replace(quota.policy, provider_id='clair', free_grant=200, verified_remaining=200, cap=10))
    stream, _, _, subscriptions, job = ready(w, pin=pin, provider=provider)
    claim = w.jobs.claim_execution()
    result = execute(w, claim, response(w, stream, state))
    assert result.status == 'PERSISTED' and result.observation_id is not None
    rows = attempts(w); assert len(rows) == 1
    row = rows[0]
    assert row.real_job_id == job and row.stream_id == stream and row.stream_sequence == 1
    assert row.availability == state and row.simulated is False, (row.error_code, row.error_details)
    assert row.verified_pin == pin
    if state == 'UNAVAILABLE': assert row.price_amount is None and row.price_currency is None
    else: assert row.price_amount > 0 and row.price_currency == 'INR'
    assert quota.ledger.reserve(provider, claim.request_id).state == 'CHARGED'
    with Session(w.databases.application) as session:
        assert session.get(db.UserSubscription, subscriptions[0]).next_check_at > row.check_completed_at
        assert session.scalar(select(func.count()).select_from(db.StockEvent)) == 0
        assert session.scalar(select(func.count()).select_from(db.NotificationOutbox)) == 0


def test_recurring_cycles_retain_old_rows_and_get_fresh_request_identity(recurring, quota):
    from backend.app.real_checks.models import RealCheckJob
    w = recurring; stream, _, _, subscriptions, first = ready(w)
    a = w.jobs.claim_execution(); assert execute(w, a, response(w, stream)).status == 'PERSISTED'
    assert w.jobs.admit(stream) is None
    w.mutate(update(db.UserSubscription).where(db.UserSubscription.id == subscriptions[0]).values(next_check_at=func.now()-text("interval '1 second'")))
    second = w.jobs.admit(stream); b = w.jobs.claim_execution()
    assert second != first and b.request_id != a.request_id
    assert execute(w, b, response(w, stream, 'UNAVAILABLE')).status == 'PERSISTED'
    assert [r.stream_sequence for r in attempts(w)] == [1, 2]
    with Session(w.databases.application) as session:
        jobs = session.scalars(select(RealCheckJob).order_by(RealCheckJob.cycle_number)).all()
        assert [r.cycle_number for r in jobs] == [1, 2]
        assert all(r.state == 'COMPLETED' for r in jobs)
    assert quota.ledger.balance('amazon-scraper-api').used == 10


def test_concurrent_admission_claims_and_execution_charge_and_persist_once(recurring, quota):
    w = recurring; stream, _, _, _, identifier = ready(w, owners=2)
    with ThreadPoolExecutor(max_workers=5) as pool:
        assert set(pool.map(lambda _: w.jobs.admit(stream), range(5))) == {identifier}
        claims = list(pool.map(lambda _: w.jobs.claim_execution(), range(5)))
    claim = next(c for c in claims if c); assert sum(c is not None for c in claims) == 1
    raw = response(w, stream)
    with ThreadPoolExecutor(max_workers=4) as pool:
        outcomes = list(pool.map(lambda _: execute(w, claim, raw), range(4)))
    assert sum(o.status == 'PERSISTED' for o in outcomes) == 1
    assert len(attempts(w)) == 1 and quota.ledger.balance('amazon-scraper-api').used == 5


@pytest.mark.parametrize('raw', [OfflineFailure.TIMEOUT, HTTPResponse(b'{}', status=504)])
def test_uncertain_timeout_persists_unknown_but_blocks_new_cycle_without_refund(recurring, quota, raw):
    from backend.app.real_checks.models import RealCheckJob
    w = recurring; stream, _, _, subscriptions, job = ready(w)
    claim = w.jobs.claim_execution(); assert execute(w, claim, raw).status == 'PERSISTED'
    row = attempts(w)[0]
    assert row.availability == 'UNKNOWN' and row.error_code == 'TIMEOUT' and row.price_amount is None
    with Session(w.databases.application) as session: assert session.get(RealCheckJob, job).state == 'RECONCILE'
    w.mutate(update(db.UserSubscription).where(db.UserSubscription.id == subscriptions[0]).values(next_check_at=func.now()-text("interval '1 second'")))
    assert w.jobs.admit(stream) == job and w.jobs.claim_execution() is None
    assert quota.ledger.reserve('amazon-scraper-api', claim.request_id).state == 'UNCERTAIN'
    assert quota.ledger.balance('amazon-scraper-api').used == 5


def test_invalid_two_hundred_evidence_is_charged_unknown_not_available(recurring, quota):
    w = recurring; ready(w); claim = w.jobs.claim_execution()
    assert execute(w, claim, HTTPResponse(b'{}')).status == 'PERSISTED'
    row = attempts(w)[0]
    assert row.availability == 'UNKNOWN' and row.error_code == 'IDENTITY_MISMATCH'
    assert row.price_amount is None and row.observed_at is None
    assert quota.ledger.reserve('amazon-scraper-api', claim.request_id).state == 'CHARGED'


def test_quota_denial_is_not_a_provider_observation(recurring):
    w = recurring; ready(w); claim = w.jobs.claim_execution()
    assert execute(w, claim, HTTPResponse(b'{}')).status == 'NOT_DISPATCHED'
    assert attempts(w) == []


@pytest.mark.parametrize('mutation', ['pause', 'disabled', 'unsubscribe'])
def test_owner_revocation_during_fixture_execution_rejects_result_without_refund(recurring, quota, monkeypatch, mutation):
    w = recurring; stream, _, users, subscriptions, _ = ready(w)
    claim = w.jobs.claim_execution(); original = OfflineTransport.exchange
    def exchange(transport, request):
        if mutation == 'pause': w.mutate(update(db.UserSubscription).where(db.UserSubscription.id == subscriptions[0]).values(status='PAUSED'))
        elif mutation == 'disabled': w.mutate(update(db.User).where(db.User.id == users[0]).values(status='DISABLED'))
        else: w.mutate(delete(db.UserSubscription).where(db.UserSubscription.id == subscriptions[0]))
        return original(transport, request)
    monkeypatch.setattr(OfflineTransport, 'exchange', exchange)
    assert execute(w, claim, response(w, stream)).status == 'REJECTED'
    assert attempts(w) == [] and quota.ledger.balance('amazon-scraper-api').used == 5


def test_beneficiary_snapshot_excludes_late_join_and_changed_shared_owner(recurring, quota, monkeypatch):
    w = recurring; stream, product, users, subs, _ = ready(w, owners=2)
    claim = w.jobs.claim_execution(); original = OfflineTransport.exchange
    with Session(w.databases.application) as session:
        from backend.app.real_checks.models import RealCheckJob
        sponsor = session.get(RealCheckJob, claim.job_id).sponsor_id
        other = users[1] if users[0] == sponsor else users[0]
        other_sub = subs[users.index(other)]
    late = w.owner(); late_sub = w.subscribe(late, product)
    w.mutate(update(db.UserSubscription).where(db.UserSubscription.id == other_sub).values(status='PAUSED'))
    w.mutate(update(db.UserSubscription).where(db.UserSubscription.id == other_sub).values(status='ACTIVE'))
    assert execute(w, claim, response(w, stream)).status == 'PERSISTED'
    with Session(w.databases.application) as session:
        assert session.get(db.UserSubscription, other_sub).next_check_at < session.scalar(select(func.now()))
        assert session.get(db.UserSubscription, late_sub).next_check_at < session.scalar(select(func.now()))
        sponsor_sub = subs[users.index(sponsor)]
        assert session.get(db.UserSubscription, sponsor_sub).next_check_at > session.scalar(select(func.now()))


def test_provider_fixture_processing_holds_no_database_or_account_locks(recurring, quota, monkeypatch):
    w = recurring; stream, product, users, _, _ = ready(w); claim = w.jobs.claim_execution()
    original = OfflineTransport.exchange
    def exchange(transport, request):
        with w.databases.application.begin() as connection:
            connection.execute(text("SET LOCAL lock_timeout='250ms'"))
            for table, identifier in (('users', users[0]), ('products', product), ('real_check_jobs', claim.job_id)):
                connection.execute(text(f'SELECT id FROM stocktracker.{table} WHERE id=:id FOR UPDATE NOWAIT'), {'id':identifier})
        return original(transport, request)
    monkeypatch.setattr(OfflineTransport, 'exchange', exchange)
    assert execute(w, claim, response(w, stream)).status == 'PERSISTED'


def test_pre_intent_reserved_recovery_reuses_request_but_dispatches_once(recurring, quota):
    w = recurring; stream, _, _, _, _ = ready(w); old = w.jobs.claim_execution()
    receipt = quota.ledger.reserve('amazon-scraper-api', old.request_id)
    w.expire(old); assert w.jobs.recover()['ready'] == 1
    new = w.jobs.claim_execution()
    assert new.request_id == old.request_id and new.generation == old.generation + 1
    assert execute(w, old, response(w, stream)).status == 'NOT_DISPATCHED'
    assert execute(w, new, response(w, stream)).status == 'PERSISTED'
    assert quota.ledger.reserve('amazon-scraper-api', new.request_id).id == receipt.id
    assert quota.ledger.balance('amazon-scraper-api').used == 5


def test_expiry_after_dispatch_cannot_persist_or_replay(recurring, quota, monkeypatch):
    w = recurring; stream, _, _, _, _ = ready(w); claim = w.jobs.claim_execution()
    original = OfflineTransport.exchange
    def exchange(transport, request):
        w.expire(claim)
        return original(transport, request)
    monkeypatch.setattr(OfflineTransport, 'exchange', exchange)
    assert execute(w, claim, response(w, stream)).status == 'REJECTED'
    assert not attempts(w)
    assert w.jobs.recover()['reconcile'] == 1
    assert w.jobs.admit(stream) == claim.job_id and w.jobs.claim_execution() is None
    assert quota.ledger.balance('amazon-scraper-api').used == 5


def test_lease_expiry_during_quota_commit_prevents_fixture_execution(recurring, quota, monkeypatch):
    from backend.app.quotas.service import QuotaLedger
    from backend.app.real_checks.execution import OfflineCheckExecutor
    w = recurring; stream, _, _, _, _ = ready(w); claim = w.jobs.claim_execution()
    raw = response(w, stream); transport = OfflineTransport([raw])
    original = QuotaLedger.begin_dispatch
    def permission(ledger, provider, key):
        allowed = original(ledger, provider, key)
        w.expire(claim)
        return allowed
    monkeypatch.setattr(QuotaLedger, 'begin_dispatch', permission)
    with OfflineCheckExecutor(w.databases.app_target, transport) as executor:
        assert executor.run(claim).status == 'NOT_DISPATCHED'
    assert transport.exchange(None) == raw
    assert attempts(w) == []
    assert quota.ledger.reserve('amazon-scraper-api', claim.request_id).state == 'UNCERTAIN'
    assert quota.ledger.balance('amazon-scraper-api').used == 5


def test_observation_job_and_due_updates_roll_back_together_on_commit_failure(recurring, quota, monkeypatch):
    from backend.app.real_checks.execution import OfflineCheckExecutor
    from backend.app.real_checks.service import JobDenied
    from backend.app.real_checks.models import RealCheckJob
    w = recurring; stream, _, _, subscriptions, _ = ready(w); claim = w.jobs.claim_execution()
    original = OfflineTransport.exchange
    with OfflineCheckExecutor(w.databases.app_target, OfflineTransport([response(w, stream)])) as executor:
        def fail(connection): raise SQLAlchemyError('Synthetic completion commit failure')
        def exchange(transport, request):
            event.listen(executor.jobs._engine, 'commit', fail, once=True)
            return original(transport, request)
        monkeypatch.setattr(OfflineTransport, 'exchange', exchange)
        try:
            with pytest.raises(JobDenied): executor.run(claim)
        finally: event.remove(executor.jobs._engine, 'commit', fail)
    assert attempts(w) == []
    with Session(w.databases.application) as session:
        assert session.get(RealCheckJob, claim.job_id).state == 'INTENT'
        assert session.get(db.UserSubscription, subscriptions[0]).next_check_at < session.scalar(select(func.now()))
    assert quota.ledger.reserve('amazon-scraper-api', claim.request_id).state == 'CHARGED'
    assert quota.ledger.balance('amazon-scraper-api').used == 5


def test_settlement_commit_failure_retains_uncertain_debit_and_unknown_evidence(recurring, quota, monkeypatch):
    from backend.app.real_checks.execution import OfflineCheckExecutor
    from backend.app.real_checks.models import RealCheckJob
    w = recurring; stream, _, _, _, job = ready(w); claim = w.jobs.claim_execution()
    original = OfflineTransport.exchange
    with OfflineCheckExecutor(w.databases.app_target, OfflineTransport([response(w, stream)])) as executor:
        def fail(connection): raise SQLAlchemyError('Synthetic settlement commit failure')
        def exchange(transport, request):
            event.listen(executor._ledger._engine, 'commit', fail, once=True)
            return original(transport, request)
        monkeypatch.setattr(OfflineTransport, 'exchange', exchange)
        try:
            assert executor.run(claim).status == 'PERSISTED'
        finally: event.remove(executor._ledger._engine, 'commit', fail)
    row = attempts(w)[0]
    assert row.availability == 'UNKNOWN' and row.price_amount is None and row.observed_at is None
    with Session(w.databases.application) as session:
        assert session.get(RealCheckJob, job).state == 'RECONCILE'
    assert quota.ledger.reserve('amazon-scraper-api', claim.request_id).state == 'UNCERTAIN'
    assert quota.ledger.balance('amazon-scraper-api').used == 5


def test_quota_race_cannot_exceed_free_cap_or_fabricate_denied_observations(recurring, quota):
    w = recurring; streams = [ready(w)[0] for _ in range(6)]
    claims = [w.jobs.claim_execution() for _ in streams]
    raws = {stream: response(w, stream) for stream in streams}
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda c: execute(w, c, raws[c.stream_id]), claims))
    assert sum(r.status == 'PERSISTED' for r in results) == 4
    assert sum(r.status == 'NOT_DISPATCHED' for r in results) == 2
    assert len(attempts(w)) == 4 and quota.ledger.balance('amazon-scraper-api').used == 20


def test_only_claim_time_unchanged_owners_share_a_check_and_one_fair_turn(recurring, quota):
    w = recurring; stream, _, users, subscriptions, _ = ready(w, owners=2)
    claim = w.jobs.claim_execution(); assert execute(w, claim, response(w, stream)).status == 'PERSISTED'
    with Session(w.databases.application) as session:
        now = session.scalar(select(func.clock_timestamp()))
        assert all(session.get(db.UserSubscription, sub).next_check_at > now for sub in subscriptions)
        assert sum(session.get(db.User, user).real_check_turn for user in users) == 1
        assert all(session.get(db.User, user).scheduler_turn == 0 for user in users)
    assert len(attempts(w)) == 1 and quota.ledger.balance('amazon-scraper-api').used == 5


@pytest.mark.parametrize('change', ['pin', 'asin', 'currency'])
def test_bad_provider_evidence_stays_unknown_in_the_original_pin_stream(recurring, quota, change):
    w = recurring
    quota.provision(replace(quota.policy, provider_id='clair', free_grant=200, verified_remaining=200, cap=10))
    stream, _, _, _, _ = ready(w, pin='700001', provider='clair')
    payload = json.loads(response(w, stream).body)
    if change == 'pin': payload['product']['delivery_location'] = 'Delhi 110001'
    elif change == 'asin': payload['product']['asin'] = 'B0WRONG001'
    else: payload['product']['currency'] = 'USD'
    claim = w.jobs.claim_execution()
    assert execute(w, claim, HTTPResponse(json.dumps(payload).encode())).status == 'PERSISTED'
    row = attempts(w)[0]
    assert row.stream_id == stream and row.tracking_context == 'PIN:700001'
    assert row.availability == 'UNKNOWN' and row.price_amount is None and row.verified_pin is None
    assert row.mock_sequence is None


def test_same_asin_general_and_pin_streams_keep_separate_prices_and_sequences(recurring, quota):
    w = recurring
    quota.provision(replace(quota.policy, provider_id='clair', free_grant=200, verified_remaining=200, cap=10))
    general, product, _, _, _ = ready(w)
    with Session(w.databases.application) as session:
        asin = session.get(db.Product, product).external_id
    # Both immutable identities are correct when first inserted.
    pin, pin_product = w.stream(pin='700001', provider='clair', asin=asin)
    w.subscribe(w.owner(), pin_product); w.jobs.admit(pin)
    for _ in range(2):
        claim = w.jobs.claim_execution(); assert execute(w, claim, response(w, claim.stream_id)).status == 'PERSISTED'
    rows = attempts(w)
    assert {r.stream_id for r in rows} == {general, pin}
    assert [r.stream_sequence for r in rows] == [1, 1]
    assert {r.price_amount for r in rows} == {4013, 4014}
    assert {r.verified_pin for r in rows} == {None, '700001'}


def test_database_binds_each_observation_to_its_job_stream_and_preserves_snapshot_identity(recurring, quota):
    from backend.app.real_checks.models import RealCheckBeneficiary, RealCheckJob
    w = recurring; first, _, _, _, _ = ready(w)
    claim = w.jobs.claim_execution(); assert execute(w, claim, response(w, first)).status == 'PERSISTED'
    _, _, _, _, second_job = ready(w)
    row = attempts(w)[0]
    with pytest.raises(IntegrityError):
        w.mutate(update(db.StockCheckAttempt).where(db.StockCheckAttempt.id == row.id).values(real_job_id=second_job))
    with pytest.raises(ProgrammingError):
        w.mutate(update(RealCheckBeneficiary).where(RealCheckBeneficiary.job_id == claim.job_id).values(user_id=uuid4()))
    for field, value in [('kind', 'LIFECYCLE'), ('cycle_number', 999)]:
        with pytest.raises(ProgrammingError):
            w.mutate(update(RealCheckJob).where(RealCheckJob.id == claim.job_id).values(**{field:value}))


@pytest.mark.parametrize('phase', ['dispatch', 'settlement', 'before_completion_commit', 'after_completion_commit'])
def test_process_crash_preserves_billing_and_atomic_completion(recurring, quota, phase):
    from backend.app.real_checks.models import RealCheckJob
    from backend.app.database import migrations as m
    w = recurring; stream, _, _, subscriptions, job = ready(w)
    raw = response(w, stream).body.decode('utf-8')
    code = """import os
from sqlalchemy import event
from backend.app.database import migrations as m
from backend.app.providers.amazon.transport import HTTPResponse, OfflineTransport
from backend.app.real_checks.execution import OfflineCheckExecutor
target=m.load_target('test','application',env_file=m.ROOT/'.env')
with OfflineCheckExecutor(target, OfflineTransport([HTTPResponse(RAW.encode('utf-8'))])) as executor:
    claim=executor.jobs.claim_execution()
    original=OfflineTransport.exchange
    def exchange(transport, request):
        if PHASE == 'dispatch': os._exit(7)
        if PHASE == 'before_completion_commit':
            event.listen(executor.jobs._engine,'commit',lambda connection: os._exit(7),once=True)
        return original(transport,request)
    OfflineTransport.exchange=exchange
    if PHASE == 'settlement': executor.jobs.complete_execution=lambda *args: os._exit(7)
    assert executor.run(claim).status=='PERSISTED'
    os._exit(7)
""".replace('RAW', repr(raw)).replace('PHASE', repr(phase))
    result = subprocess.run([sys.executable, '-B', '-c', code], cwd=str(m.ROOT), capture_output=True, text=True, timeout=40)
    assert result.returncode == 7
    with Session(w.databases.application) as session:
        stored = session.get(RealCheckJob, job)
        key = stored.request_id
        if phase == 'after_completion_commit':
            assert stored.state == 'COMPLETED' and len(attempts(w)) == 1
            assert session.get(db.UserSubscription, subscriptions[0]).next_check_at > session.scalar(select(func.now()))
            assert w.jobs.admit(stream) is None
        else:
            assert stored.state == 'INTENT' and attempts(w) == []
            assert session.get(db.UserSubscription, subscriptions[0]).next_check_at < session.scalar(select(func.now()))
            w.expire(SimpleNamespace(job_id=stored.id)); assert w.jobs.recover()['reconcile'] == 1
            assert w.jobs.admit(stream) == job and w.jobs.claim_execution() is None
    state = quota.ledger.reserve('amazon-scraper-api', key).state
    assert state == ('UNCERTAIN' if phase == 'dispatch' else 'CHARGED')
    assert quota.ledger.balance('amazon-scraper-api').used == 5
