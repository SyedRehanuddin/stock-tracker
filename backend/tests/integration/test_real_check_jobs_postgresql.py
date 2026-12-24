"""Committed synthetic lifecycle tests; never dispatch, fetch or save observations."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4
import subprocess
import sys

import pytest
from sqlalchemy import delete, event, func, select, text, update
from sqlalchemy.exc import IntegrityError, ProgrammingError, SQLAlchemyError
from sqlalchemy.orm import Session

from backend.app.database import models as db
from backend.app.providers import AmazonTrackingScope, OfferContext, ProductIdentity, TrackingMode
from backend.app.observations.tracking import _offer_key, encode_scope, tracking_product
from backend.app.database import migrations as m
from backend.tests.integration.test_provider_quotas_postgresql import quota

pytestmark = pytest.mark.db_integration


@pytest.fixture
def work(databases):
    from backend.app.real_checks.models import RealCheckJob, RealCheckBeneficiary
    from backend.app.real_checks.service import RealCheckJobs
    users, products, streams, subscriptions = [], [], [], []
    def owner():
        with Session(databases.application) as session, session.begin():
            row = db.User(email=f'r4a-{uuid4().hex}@example.invalid')
            session.add(row); session.flush(); users.append(row.id)
            session.add(db.UserSettings(user_id=row.id))
            return row.id
    def stream(pin=None, provider='amazon-scraper-api', baseline=None, product=None, asin=None):
        scope = AmazonTrackingScope(TrackingMode.GENERAL if pin is None else TrackingMode.PIN_SPECIFIC, pin)
        context = OfferContext(tracking=scope)
        with Session(databases.application) as session, session.begin():
            if product is None:
                product = tracking_product(ProductIdentity('amazon-in', asin or 'B0' + uuid4().hex[:8].upper()),
                                           context, 'Synthetic offline R4A object')
                session.add(product); session.flush(); products.append(product.id)
                product_id = product.id
            else:
                product_id = product
            value = db.ObservationStream(product_id=product_id, namespace='amazon-in',
                external_id=session.get(db.Product, product_id).external_id,
                tracking_context=encode_scope(scope), simulated=False, provider_id=provider,
                offer_key=_offer_key(context), baseline_version=baseline or
                ('clair-pin-receipt-v1' if provider == 'clair' else 'asa-product-receipt-v1'))
            session.add(value); session.flush(); streams.append(value.id)
            return value.id, product_id
    def subscribe(user, product, seconds=-60):
        with Session(databases.application) as session, session.begin():
            now = session.scalar(select(func.clock_timestamp()))
            value = db.UserSubscription(user_id=user, product_id=product,
                                        next_check_at=now + timedelta(seconds=seconds))
            session.add(value); session.flush(); subscriptions.append(value.id)
            return value.id
    def mutate(statement):
        with databases.application.begin() as connection:
            connection.execute(statement)
    def expire(claim):
        # Move the entire lease into the past without sleeping or weakening checks.
        with databases.migration.begin() as connection:
            connection.execute(text("UPDATE stocktracker.real_check_jobs SET claimed_at=claimed_at-interval '1 hour', lease_expires_at=lease_expires_at-interval '1 hour', dispatch_intent_at=dispatch_intent_at-interval '1 hour' WHERE id=:id"), {'id': claim.job_id})
    with RealCheckJobs(databases.app_target) as jobs:
        data = SimpleNamespace(jobs=jobs, owner=owner, stream=stream, subscribe=subscribe,
                               mutate=mutate, expire=expire, databases=databases)
        try:
            yield data
        finally:
            with databases.migration.begin() as connection:
                job_ids = select(RealCheckJob.id).where(RealCheckJob.stream_id.in_(streams))
                connection.execute(delete(db.StockCheckAttempt).where(db.StockCheckAttempt.real_job_id.in_(job_ids)))
                connection.execute(delete(RealCheckBeneficiary).where(RealCheckBeneficiary.job_id.in_(job_ids)))
                connection.execute(delete(RealCheckJob).where(RealCheckJob.stream_id.in_(streams)))
                connection.execute(delete(db.UserSubscription).where(db.UserSubscription.id.in_(subscriptions)))
                connection.execute(delete(db.ObservationStream).where(db.ObservationStream.id.in_(streams)))
                connection.execute(delete(db.Product).where(db.Product.id.in_(products)))
                connection.execute(delete(db.UserSettings).where(db.UserSettings.user_id.in_(users)))
                connection.execute(delete(db.User).where(db.User.id.in_(users)))


def ready(w, **kwargs):
    user = w.owner(); stream, product = w.stream(**kwargs)
    subscription = w.subscribe(user, product)
    job = w.jobs.enqueue(stream)
    return user, product, subscription, stream, job


def job_row(w, claim):
    from backend.app.real_checks.models import RealCheckJob
    with Session(w.databases.application) as session:
        return session.get(RealCheckJob, claim.job_id)


def test_claim_is_committed_and_duplicate_completion_is_rejected(work):
    w = work; user, product, subscription, stream, identifier = ready(w)
    claim = w.jobs.claim()
    assert claim.job_id == identifier and claim.stream_id == stream and claim.generation == 1
    assert w.jobs.claim() is None
    assert job_row(w, claim).state == 'LEASED'
    assert w.jobs.complete_offline(claim) is True
    assert w.jobs.complete_offline(claim) is False
    with Session(w.databases.application) as session:
        assert session.get(db.User, user).scheduler_turn == 0
        assert session.get(db.User, user).real_check_turn > 0
        assert session.scalar(select(func.count()).select_from(db.StockCheckAttempt)) == 0
        assert session.scalar(select(func.count()).select_from(db.StockEvent)) == 0
        assert session.scalar(select(func.count()).select_from(db.NotificationOutbox)) == 0
        assert session.get(db.UserSubscription, subscription).next_check_at < session.scalar(select(func.now()))


def test_shared_context_enqueues_and_claims_exactly_once_concurrently(work):
    w = work; user, product, _, stream, identifier = ready(w)
    w.subscribe(w.owner(), product)
    with ThreadPoolExecutor(max_workers=6) as pool:
        assert set(pool.map(lambda _: w.jobs.enqueue(stream), range(8))) == {identifier}
        claims = list(pool.map(lambda _: w.jobs.claim(), range(8)))
    assert len([c for c in claims if c is not None]) == 1


def test_independent_provider_pin_and_baseline_contexts_are_not_deduplicated(work):
    w = work
    _, product, _, stream, _ = ready(w)
    second, _ = w.stream(provider='clair', baseline='clair-general-unvalidated', product=product)
    with pytest.raises(ValueError): w.jobs.enqueue(second)
    # Baseline changes remain isolated; unapproved baseline versions fail closed.
    third, _ = w.stream(baseline='future-baseline', product=product)
    with pytest.raises(ValueError): w.jobs.enqueue(third)
    _, _, _, pin_stream, _ = ready(w, pin='700001', provider='clair')
    claims = [w.jobs.claim(), w.jobs.claim()]
    assert {c.stream_id for c in claims} == {stream, pin_stream}


def test_fair_order_credits_only_shared_sponsor_and_preserves_due_order(work):
    w = work; first, second = w.owner(), w.owner()
    expected = []
    for user, seconds in ((first, -300), (first, -200), (second, -100)):
        stream, product = w.stream(); w.subscribe(user, product, seconds)
        w.jobs.enqueue(stream); expected.append(stream)
    assert [w.jobs.claim().stream_id for _ in range(3)] == [expected[0], expected[2], expected[1]]


def test_recovery_fences_old_token_and_preserves_request_identity(work):
    w = work; ready(w); old = w.jobs.claim(); w.expire(old)
    assert not w.jobs.complete_offline(old)
    assert w.jobs.recover() == {'ready': 1, 'reconcile': 0}
    new = w.jobs.claim()
    assert new.job_id == old.job_id and new.request_id == old.request_id
    assert new.generation == old.generation + 1 and new.token != old.token
    assert not w.jobs.record_dispatch_intent(old)
    assert not w.jobs.complete_offline(old)
    assert w.jobs.complete_offline(new)


def test_committed_intent_never_automatically_retries_after_lease_expiry(work):
    w = work; ready(w); claim = w.jobs.claim()
    assert w.jobs.record_dispatch_intent(claim)
    assert not w.jobs.record_dispatch_intent(claim)
    w.expire(claim)
    assert w.jobs.recover() == {'ready': 0, 'reconcile': 1}
    assert job_row(w, claim).state == 'RECONCILE'
    assert w.jobs.claim() is None and not w.jobs.complete_offline(claim)


@pytest.mark.parametrize('mutation', ['paused', 'global_pause', 'disabled', 'unsubscribe', 'pause_resume', 'settings_resume'])
@pytest.mark.parametrize('operation', ['intent', 'complete'])
def test_current_authorization_is_rechecked_and_aba_does_not_revive_claim(work, mutation, operation):
    w = work; user, product, subscription, _, _ = ready(w); claim = w.jobs.claim()
    if mutation == 'unsubscribe':
        w.mutate(delete(db.UserSubscription).where(db.UserSubscription.id == subscription))
        w.subscribe(user, product)
    elif mutation in {'paused', 'pause_resume'}:
        w.mutate(update(db.UserSubscription).where(db.UserSubscription.id == subscription).values(status='PAUSED'))
        if mutation == 'pause_resume':
            w.mutate(update(db.UserSubscription).where(db.UserSubscription.id == subscription).values(status='ACTIVE'))
    elif mutation == 'disabled':
        w.mutate(update(db.User).where(db.User.id == user).values(status='DISABLED'))
    else:
        w.mutate(update(db.UserSettings).where(db.UserSettings.user_id == user).values(paused=True))
        if mutation == 'settings_resume':
            w.mutate(update(db.UserSettings).where(db.UserSettings.user_id == user).values(paused=False))
    action = w.jobs.record_dispatch_intent if operation == 'intent' else w.jobs.complete_offline
    assert action(claim) is False
    assert job_row(w, claim).state == 'CANCELED'


def test_forged_generation_token_and_identity_cannot_complete(work):
    w = work; ready(w); claim = w.jobs.claim()
    for changes in ({'token': 'x' * 43}, {'generation': claim.generation + 1},
                    {'request_id': uuid4()}, {'stream_id': uuid4()}, {'job_id': uuid4()}):
        assert not w.jobs.complete_offline(replace(claim, **changes))
    assert w.jobs.complete_offline(claim)


def test_no_account_product_or_job_locks_survive_claim_return(work):
    w = work; user, product, _, _, _ = ready(w); claim = w.jobs.claim()
    with w.databases.application.begin() as connection:
        connection.execute(text("SET LOCAL lock_timeout='250ms'"))
        for table, identifier in (('users', user), ('products', product), ('real_check_jobs', claim.job_id)):
            connection.execute(text(f'SELECT id FROM stocktracker.{table} WHERE id=:id FOR UPDATE NOWAIT'), {'id': identifier})


def test_claim_commit_failure_grants_no_claim_or_fair_credit(work):
    from backend.app.real_checks.service import JobDenied
    w = work; user, _, _, _, _ = ready(w)
    def fail(connection): raise SQLAlchemyError('Synthetic commit failure')
    event.listen(w.jobs._engine, 'commit', fail, once=True)
    try:
        with pytest.raises(JobDenied): w.jobs.claim()
    finally:
        event.remove(w.jobs._engine, 'commit', fail)
    with Session(w.databases.application) as session:
        assert session.get(db.User, user).real_check_turn == 0
    assert w.jobs.claim().generation == 1


@pytest.mark.parametrize('phase', ['claimed', 'intent', 'before_commit'])
def test_process_exit_recovers_without_new_request_or_automatic_retry(work, phase):
    w = work; ready(w)
    code = """import os
from backend.app.database import migrations as m
from backend.app.real_checks.service import RealCheckJobs
from sqlalchemy import event
target=m.load_target('test','application',env_file=m.ROOT/'.env')
with RealCheckJobs(target) as jobs:
    if PHASE == 'before_commit':
        event.listen(jobs._engine,'commit',lambda connection: os._exit(0))
    claim=jobs.claim()
    if PHASE == 'intent':
        assert jobs.record_dispatch_intent(claim)
    print(str(claim.job_id),str(claim.request_id),flush=True)
    os._exit(0)
""".replace('PHASE', repr(phase))
    result = subprocess.run([sys.executable, '-B', '-c', code], cwd=str(m.ROOT),
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0
    from backend.app.real_checks.models import RealCheckJob
    with Session(w.databases.application) as session:
        row = session.scalar(select(RealCheckJob))
        assert row is not None
        if phase == 'before_commit':
            assert row.state == 'READY' and row.generation == 0
            assert row.sponsor_id is None
            assert w.jobs.claim().generation == 1
            return
        assert str(row.request_id) in result.stdout
        old_key = row.request_id
        claim_stub = SimpleNamespace(job_id=row.id)
    w.expire(claim_stub)
    if phase == 'intent':
        assert w.jobs.recover()['reconcile'] == 1 and w.jobs.claim() is None
    else:
        assert w.jobs.recover()['ready'] == 1
        assert w.jobs.claim().request_id == old_key


@pytest.mark.parametrize('billing', ['RESERVED', 'UNCERTAIN', 'CHARGED', 'RELEASED'])
def test_recovery_never_settles_refunds_or_replaces_a_quota_debit(work, quota, billing):
    w = work; ready(w); claim = w.jobs.claim(); provider = 'amazon-scraper-api'
    receipt = quota.ledger.reserve(provider, claim.request_id)
    if billing in {'UNCERTAIN', 'CHARGED'}:
        assert quota.ledger.begin_dispatch(provider, claim.request_id)
        quota.ledger.settle(provider, claim.request_id, billing)
    elif billing == 'RELEASED':
        quota.ledger.settle(provider, claim.request_id, billing, not_sent=True)
    before = quota.ledger.balance(provider)
    w.expire(claim)
    result = w.jobs.recover()
    assert result == ({'ready': 1, 'reconcile': 0} if billing == 'RESERVED' else {'ready': 0, 'reconcile': 1})
    replay = quota.ledger.reserve(provider, claim.request_id)
    assert replay.id == receipt.id and replay.state == billing and replay.replayed
    assert quota.ledger.balance(provider) == before
    assert job_row(w, claim).request_id == claim.request_id


def test_intent_and_cancellation_cannot_refund_an_uncertain_request(work, quota):
    w = work; user, _, _, _, _ = ready(w); claim = w.jobs.claim()
    provider = 'amazon-scraper-api'; quota.ledger.reserve(provider, claim.request_id)
    assert w.jobs.record_dispatch_intent(claim)
    assert quota.ledger.begin_dispatch(provider, claim.request_id)
    w.mutate(update(db.User).where(db.User.id == user).values(status='DISABLED'))
    assert not w.jobs.complete_offline(claim)
    assert job_row(w, claim).state == 'RECONCILE'
    assert quota.ledger.reserve(provider, claim.request_id).state == 'UNCERTAIN'
    assert quota.ledger.balance(provider).used == 5


@pytest.mark.parametrize('change', ['paused', 'disabled', 'future', 'global_pause'])
def test_ineligible_subscriptions_cannot_sponsor_a_claim(work, change):
    w = work; user, _, subscription, _, _ = ready(w)
    if change == 'paused':
        statement = update(db.UserSubscription).where(db.UserSubscription.id == subscription).values(status='PAUSED')
    elif change == 'future':
        statement = update(db.UserSubscription).where(db.UserSubscription.id == subscription).values(next_check_at=func.now() + text("interval '1 day'"))
    elif change == 'disabled':
        statement = update(db.User).where(db.User.id == user).values(status='DISABLED')
    else:
        statement = update(db.UserSettings).where(db.UserSettings.user_id == user).values(paused=True)
    w.mutate(statement)
    assert w.jobs.claim() is None


def test_missing_entitlement_does_not_get_provisioned_by_lifecycle(work):
    from backend.app.quotas.service import QuotaDenied, QuotaLedger
    w = work; ready(w); claim = w.jobs.claim()
    assert w.jobs.record_dispatch_intent(claim)
    with QuotaLedger(w.databases.app_target) as ledger:
        with pytest.raises(QuotaDenied): ledger.reserve('amazon-scraper-api', claim.request_id)
    assert w.jobs.complete_offline(claim)


def test_parallel_expiry_recovery_and_claims_have_one_new_generation(work):
    w = work; ready(w); old = w.jobs.claim(); w.expire(old)
    with ThreadPoolExecutor(max_workers=6) as pool:
        recovered = list(pool.map(lambda _: w.jobs.recover(), range(6)))
        claims = [item for item in pool.map(lambda _: w.jobs.claim(), range(6)) if item]
    assert sum(item['ready'] for item in recovered) == 1
    assert len(claims) == 1 and claims[0].generation == 2
    assert not w.jobs.complete_offline(old) and w.jobs.complete_offline(claims[0])


def test_shared_sponsor_credit_does_not_invalidate_other_inflight_jobs(work):
    w = work; user, product, _, first, _ = ready(w)
    other = w.owner(); w.subscribe(other, product)
    second, second_product = w.stream(); w.subscribe(user, second_product); w.jobs.enqueue(second)
    a = w.jobs.claim(); b = w.jobs.claim()
    assert {a.stream_id, b.stream_id} == {first, second}
    with Session(w.databases.application) as session:
        turns = [session.get(db.User, owner).real_check_turn for owner in (user, other)]
        assert turns == [2, 0]  # shared beneficiary does not consume a fair turn
        assert session.get(db.User, user).scheduler_turn == session.get(db.User, other).scheduler_turn == 0
    assert w.jobs.complete_offline(a) and w.jobs.complete_offline(b)


def test_current_product_identity_is_revalidated_before_completion(work):
    w = work; _, product, _, _, _ = ready(w); claim = w.jobs.claim()
    # Offer semantics are snapshotted by R2 even though the product's opaque
    # selector fields are not a composite FK; a change cannot repurpose a claim.
    w.mutate(update(db.Product).where(db.Product.id == product).values(seller_id='synthetic-changed-selector'))
    assert not w.jobs.complete_offline(claim)
    assert job_row(w, claim).state == 'CANCELED'


@pytest.mark.parametrize('value', [True, 0, 4, 301, 1.5, None])
def test_lease_bounds_fail_before_any_claim(work, value):
    with pytest.raises(ValueError): work.jobs.claim(lease_seconds=value)


@pytest.mark.parametrize('value', [True, 0, 101, 1.5, None])
def test_recovery_batch_bounds_fail_before_any_mutation(work, value):
    with pytest.raises(ValueError): work.jobs.recover(limit=value)


def test_job_constraints_and_immutable_identity_column_permissions(work):
    from backend.app.real_checks.models import RealCheckJob
    w = work; ready(w); claim = w.jobs.claim()
    for name, value in (('stream_id', uuid4()), ('request_id', uuid4()), ('id', uuid4())):
        with pytest.raises(ProgrammingError) as error:
            w.mutate(update(RealCheckJob).where(RealCheckJob.id == claim.job_id).values(**{name: value}))
        assert error.value.orig.sqlstate == '42501'
    with pytest.raises(ProgrammingError): w.mutate(delete(RealCheckJob).where(RealCheckJob.id == claim.job_id))
    for values in ({'generation': -1}, {'lease_expires_at': claim.expires_at + timedelta(days=1)},
                   {'claim_digest': 'bad'}, {'state': 'DELIVERED'}):
        with pytest.raises(IntegrityError):
            w.mutate(update(RealCheckJob).where(RealCheckJob.id == claim.job_id).values(**values))
