"""Actual guarded offline execution; no live API, entitlement or delivery."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
import json
import socket
import subprocess
import sys
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import delete, event, func, select, text, update
from sqlalchemy.exc import IntegrityError, OperationalError, ProgrammingError
from sqlalchemy.orm import Session

from backend.app.auth.service import AuthFailure
from backend.app.database import models as db
from backend.app.events.tracking_models import TrackingAlertDecision as Decision, TrackingAlertPreference as Preference
from backend.app.events.tracking_preferences import TrackingAlertPreferences
from backend.app.providers import Availability, Price
from backend.app.providers.amazon.transport import HTTPResponse
from backend.app.real_checks.models import RealCheckBeneficiary, RealCheckJob
from backend.tests.integration.test_price_history_postgresql import saved
from backend.tests.integration.test_real_check_jobs_postgresql import work
from backend.tests.integration.test_recurring_checks_postgresql import recurring, execute, response
from backend.tests.integration.test_provider_quotas_postgresql import quota

pytestmark = pytest.mark.db_integration


@pytest.fixture(autouse=True)
def local_database_only(monkeypatch):
    original = socket.socket.connect
    def connect(sock, address):
        if not isinstance(address, tuple) or address[0] not in {'127.0.0.1', '::1', 'localhost'}:
            pytest.fail('Offline alert test attempted an external socket')
        return original(sock, address)
    monkeypatch.setattr(socket.socket, 'connect', connect)


@pytest.fixture
def alerts(saved, recurring, quota):
    targets = []
    preferences = TrackingAlertPreferences(saved.reader.auth)
    def configure(target, amount='100', restock=True):
        return preferences.configure(target.token, target.subscription, target.stream,
            target=Price(Decimal(amount), 'INR', False) if amount is not None else None,
            restock_enabled=restock)
    def create(*, amount='100', restock=True, enabled=True, **kwargs):
        if set(kwargs) == {'product'}:
            shared = next(t for t in targets if t.product == kwargs['product'])
            user = recurring.owner()
            target = SimpleNamespace(user=user, product=shared.product, stream=shared.stream,
                subscription=recurring.subscribe(user, shared.product), token=saved.token(user))
        else:
            target = saved.create(**kwargs)
        targets.append(target)
        if enabled: configure(target, amount, restock)
        return target
    def claim(target):
        recurring.mutate(update(db.UserSubscription).where(db.UserSubscription.product_id == target.product)
            .values(next_check_at=func.now() - text("interval '1 second'")))
        assert recurring.jobs.admit(target.stream) is not None
        value = recurring.jobs.claim_execution(lease_seconds=90)
        assert value is not None and value.stream_id == target.stream
        return value
    def raw(target, amount='120', state='AVAILABLE'):
        if state == 'UNKNOWN': return HTTPResponse(b'{}')
        payload = json.loads(response(recurring, target.stream, state).body)
        if state == 'AVAILABLE':
            if 'product' in payload:
                payload['product']['price'] = int(amount) if amount is not None else None
                payload['product']['price_text'] = None
            else:
                payload['price'] = payload['price_buybox'] = int(amount) if amount is not None else None
        return HTTPResponse(json.dumps(payload).encode())
    def run(target, amount='120', state='AVAILABLE'):
        value = claim(target)
        result = execute(recurring, value, raw(target, amount, state))
        assert result.status == 'PERSISTED'
        return result, value
    def decisions(target):
        with Session(recurring.databases.application) as session:
            return session.scalars(select(Decision).where(Decision.source_subscription_id == target.subscription)
                .order_by(Decision.triggering_sequence)).all()
    try:
        yield SimpleNamespace(create=create, configure=configure, claim=claim, raw=raw, run=run,
            decisions=decisions, preferences=preferences, saved=saved, w=recurring, quota=quota)
    finally:
        with recurring.databases.migration.begin() as connection:
            connection.execute(delete(Decision).where(Decision.recipient_id.in_([t.user for t in targets])))
            connection.execute(delete(Preference).where(Preference.recipient_id.in_([t.user for t in targets])))


def test_initial_below_target_and_exact_crossing_are_different_decisions(alerts):
    target = alerts.create()
    alerts.run(target, '90'); alerts.run(target, '120'); alerts.run(target, '100'); alerts.run(target, '100')
    rows = alerts.decisions(target)
    assert [r.kind for r in rows] == ['ALREADY_MET', 'NO_ALERT', 'TARGET_PRICE', 'ALREADY_MET']
    assert all(r.target_price_inr == 100 and r.origin == 'OFFLINE_FIXTURE' and not r.delivery_allowed for r in rows)
    assert rows[2].previous_sequence == 2 and rows[2].triggering_sequence == 3


@pytest.mark.parametrize('gap', ['UNKNOWN', 'UNAVAILABLE', 'MISSING_PRICE'])
def test_missing_target_evidence_breaks_crossing_without_skipping(alerts, gap):
    target = alerts.create(restock=False)
    alerts.run(target, '120')
    alerts.run(target, None, 'AVAILABLE' if gap == 'MISSING_PRICE' else gap)
    alerts.run(target, '90')
    assert alerts.decisions(target)[-1].kind == 'ALREADY_MET'
    assert not any(d.kind == 'TARGET_PRICE' for d in alerts.decisions(target))


def test_restock_requires_immediately_adjacent_confirmed_stock(alerts):
    target = alerts.create(amount=None)
    alerts.run(target, None, 'UNAVAILABLE'); alerts.run(target, '90')
    alerts.run(target, None, 'UNKNOWN'); alerts.run(target, '90')
    assert [d.kind for d in alerts.decisions(target)] == ['NO_ALERT', 'RESTOCK', 'NO_ALERT', 'NO_ALERT']


def test_different_owner_targets_and_preferences_share_only_the_observation(alerts):
    first = alerts.create(amount='100')
    second = alerts.create(product=first.product, amount='80')
    # Same immutable stream already exists; use a second owner subscription directly.
    alerts.run(first, '120'); alerts.run(first, '90')
    assert alerts.decisions(first)[-1].kind == 'TARGET_PRICE'
    assert alerts.decisions(second)[-1].kind == 'NO_ALERT'
    assert alerts.decisions(first)[-1].triggering_observation_id == alerts.decisions(second)[-1].triggering_observation_id


@pytest.mark.parametrize('change', ['target', 'absent_to_present', 'change_revert'])
def test_claim_snapshot_rejects_preferences_changed_during_execution(alerts, change):
    target = alerts.create(enabled=change != 'absent_to_present')
    claim = alerts.claim(target)
    if change == 'change_revert': alerts.configure(target, '80')
    alerts.configure(target, '110' if change == 'target' else '100')
    assert execute(alerts.w, claim, alerts.raw(target, '90')).status == 'PERSISTED'
    assert alerts.decisions(target) == []
    with Session(alerts.w.databases.application) as session:
        snapshot = session.scalar(select(RealCheckBeneficiary).where(RealCheckBeneficiary.job_id == claim.job_id))
        preference = session.get(Preference, (target.subscription, target.stream))
        assert snapshot.alert_preference_revision != preference.revision


def test_unchanged_preference_write_is_idempotent_and_does_not_reset_baseline(alerts):
    target = alerts.create(); initial = alerts.configure(target)
    alerts.run(target, '120')
    repeated = alerts.configure(target)
    assert repeated == initial
    alerts.run(target, '90')
    assert alerts.decisions(target)[-1].kind == 'TARGET_PRICE'


def test_changed_preference_starts_a_new_baseline_not_a_historical_crossing(alerts):
    target = alerts.create(); alerts.run(target, '120')
    snapshot = alerts.configure(target, '110')
    assert snapshot.baseline_sequence == 1
    alerts.run(target, '90')
    assert alerts.decisions(target)[-1].kind == 'ALREADY_MET'


@pytest.mark.parametrize('change', ['disabled', 'paused', 'notifications_off', 'unsubscribe'])
def test_current_authorization_and_preferences_are_revalidated(alerts, change):
    target = alerts.create(); alerts.run(target, '120'); claim = alerts.claim(target)
    if change == 'disabled':
        alerts.w.mutate(update(db.User).where(db.User.id == target.user).values(status=db.AccountStatus.DISABLED))
    elif change == 'paused':
        alerts.w.mutate(update(db.UserSubscription).where(db.UserSubscription.id == target.subscription).values(status=db.SubscriptionStatus.PAUSED))
    elif change == 'notifications_off':
        alerts.w.mutate(update(db.UserSettings).where(db.UserSettings.user_id == target.user).values(notifications_enabled=False))
    else:
        from backend.app.watchlist.service import WatchlistService
        WatchlistService(alerts.saved.reader.auth, lambda: None).remove(target.token, target.subscription)
    result = execute(alerts.w, claim, alerts.raw(target, '90'))
    assert result.status != 'PERSISTED'
    assert not any(r.kind == 'TARGET_PRICE' for r in alerts.decisions(target))


def test_globally_disabled_notifications_have_no_offline_decisions(alerts):
    target = alerts.create()
    alerts.w.mutate(update(db.UserSettings).where(db.UserSettings.user_id == target.user).values(notifications_enabled=False))
    alerts.run(target, '90')
    assert alerts.decisions(target) == []


def test_unsubscribe_detaches_historical_decisions_and_cascades_preferences(alerts):
    from backend.app.watchlist.service import WatchlistService
    target = alerts.create(); alerts.run(target, '90')
    WatchlistService(alerts.saved.reader.auth, lambda: None).remove(target.token, target.subscription)
    rows = alerts.decisions(target)
    assert len(rows) == 1 and rows[0].subscription_id is None and rows[0].source_subscription_id == target.subscription
    with Session(alerts.w.databases.application) as session:
        assert session.get(Preference, (target.subscription, target.stream)) is None


@pytest.mark.parametrize('admin', [False, True])
def test_preference_writes_cannot_cross_owner_boundaries(alerts, admin):
    owner, other = alerts.create(), alerts.create()
    if admin: alerts.w.mutate(update(db.User).where(db.User.id == other.user).values(role=db.AccountRole.ADMIN))
    with pytest.raises(AuthFailure) as caught:
        alerts.preferences.configure(other.token, owner.subscription, owner.stream, target=None, restock_enabled=True)
    assert caught.value.status == 404


def test_preference_context_must_belong_to_the_owned_product(alerts):
    first, second = alerts.create(), alerts.create()
    with pytest.raises(AuthFailure) as caught:
        alerts.preferences.configure(first.token, first.subscription, second.stream, target=None, restock_enabled=True)
    assert caught.value.status == 404


def test_concurrent_duplicate_completion_creates_one_decision_and_charge(alerts):
    target = alerts.create(); claim = alerts.claim(target); raw = alerts.raw(target, '90')
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: execute(alerts.w, claim, raw), range(2)))
    assert sum(r.status == 'PERSISTED' for r in results) == 1
    assert len(alerts.decisions(target)) == 1
    assert alerts.quota.ledger.balance('amazon-scraper-api').used == 5


def test_observation_and_decision_rollback_together_without_refunding_charge(alerts, monkeypatch):
    from backend.app.events import tracking_storage
    target = alerts.create(); claim = alerts.claim(target)
    original = tracking_storage.record_decisions
    def fail(*args):
        original(*args)
        raise ValueError('Synthetic post-decision transaction failure')
    with monkeypatch.context() as patch:
        patch.setattr(tracking_storage, 'record_decisions', fail)
        with pytest.raises(ValueError): execute(alerts.w, claim, alerts.raw(target, '90'))
    assert alerts.decisions(target) == [] and alerts.saved.read(target).extrema.observation_count == 0
    assert alerts.quota.ledger.balance('amazon-scraper-api').used == 5
    with Session(alerts.w.databases.application) as session:
        job = session.get(RealCheckJob, claim.job_id)
        assert job.state == 'INTENT'
    # No automatic dispatch retry: the charged, incomplete job requires recovery/review.
    alerts.w.expire(claim)
    assert alerts.w.jobs.recover() == {'ready': 0, 'reconcile': 1}
    assert alerts.w.jobs.claim_execution() is None


def test_decision_constraints_and_application_grants_preserve_evidence(alerts):
    target = alerts.create(); alerts.run(target, '90'); row = alerts.decisions(target)[0]
    for field, value in [('kind', 'TARGET_PRICE'), ('target_price_inr', Decimal('999')), ('delivery_allowed', True)]:
        with pytest.raises(ProgrammingError):
            alerts.w.mutate(update(Decision).where(Decision.id == row.id).values(**{field: value}))
    with pytest.raises(ProgrammingError): alerts.w.mutate(delete(Decision).where(Decision.id == row.id))
    values = {column.name: getattr(row, column.name) for column in Decision.__table__.columns}
    values['id'] = uuid4()
    with pytest.raises(IntegrityError):
        with Session(alerts.w.databases.application) as session, session.begin(): session.add(Decision(**values)); session.flush()
    with alerts.w.databases.migration.begin() as connection:
        for field, value in [('origin', 'LIVE'), ('delivery_allowed', True), ('subscription_id', uuid4())]:
            with pytest.raises(IntegrityError):
                with connection.begin_nested(): connection.execute(update(Decision).where(Decision.id == row.id).values(**{field: value}))


def test_offline_decisions_never_enter_existing_event_or_notification_apis(alerts):
    from backend.app.events.service import EventReader
    target = alerts.create(); alerts.run(target, None, 'UNAVAILABLE'); alerts.run(target, '90')
    assert alerts.decisions(target)[-1].kind == 'RESTOCK'
    assert EventReader(alerts.saved.reader.auth).history(target.token, target.subscription).items == []
    with Session(alerts.w.databases.application) as session:
        assert session.scalar(select(func.count()).select_from(db.StockEvent)) == 0
        assert session.scalar(select(func.count()).select_from(db.NotificationOutbox)) == 0


def test_preference_row_is_held_stable_through_decision_commit(alerts, monkeypatch):
    from backend.app.events import tracking_storage
    target = alerts.create(); original = tracking_storage.record_decisions
    def inspect(*args):
        inserted = original(*args)
        with alerts.w.databases.application.connect() as connection:
            with connection.begin():
                connection.execute(text("SET LOCAL lock_timeout='100ms'"))
                with pytest.raises(OperationalError) as caught:
                    connection.execute(update(Preference).where(Preference.subscription_id == target.subscription)
                        .values(target_price_inr=Decimal('999')))
                assert caught.value.orig.sqlstate == '55P03'
        return inserted
    monkeypatch.setattr(tracking_storage, 'record_decisions', inspect)
    alerts.run(target, '90')
    assert alerts.decisions(target)[0].target_price_inr == 100


@pytest.mark.parametrize('interruption', ['same_stream_unverified', 'other_provider', 'other_baseline', 'invalid_receipt'])
def test_provenance_or_other_context_attempts_break_continuity(alerts, interruption):
    target = alerts.create(restock=False); alerts.run(target, '120')
    now = datetime.now(UTC)
    if interruption in {'other_provider', 'other_baseline'}:
        kwargs = {'product': target.product}
        kwargs.update({'provider': 'synthetic-other'} if interruption == 'other_provider' else {'baseline': 'synthetic-other-baseline'})
        extra = alerts.saved.create(**kwargs)
        from backend.app.observations.tracking import save_observation
        from backend.tests.integration.test_tracking_postgresql import evidence
        from backend.app.providers import ComparisonContext, OfferContext, ProductIdentity, AmazonTrackingScope, TrackingMode
        with Session(alerts.w.databases.application) as session, session.begin():
            stream = session.get(db.ObservationStream, extra.stream)
            scope = AmazonTrackingScope(TrackingMode.GENERAL)
            save_observation(session, extra.product, evidence(provider=stream.provider_id,
                identity=ProductIdentity(stream.namespace, stream.external_id), context=OfferContext(tracking=scope),
                comparison=ComparisonContext(stream.provider_id, scope, None, stream.baseline_version),
                check_started_at=now, check_completed_at=now, observed_at=now,
                price=Price(Decimal('90'), 'INR', False)))
    elif interruption == 'same_stream_unverified':
        alerts.saved.append(target, '110', check_started_at=now, check_completed_at=now, observed_at=now)
    else:
        with alerts.w.databases.migration.begin() as connection:
            connection.execute(update(db.StockCheckAttempt).where(db.StockCheckAttempt.stream_id == target.stream)
                .values(observed_at=db.StockCheckAttempt.check_started_at - text("interval '1 second'")))
    alerts.run(target, '90')
    assert alerts.decisions(target)[-1].kind == 'ALREADY_MET'


def test_pin_specific_crossings_require_matching_delivery_evidence(alerts):
    alerts.quota.provision(replace(alerts.quota.policy, provider_id='clair', free_grant=200, verified_remaining=200, cap=10))
    target = alerts.create(provider='clair', pin='700001')
    alerts.run(target, '120')
    claim = alerts.claim(target)
    raw = json.loads(alerts.raw(target, '90').body)
    raw['product']['delivery_location'] = 'Delhi 110001'
    assert execute(alerts.w, claim, HTTPResponse(json.dumps(raw).encode())).status == 'PERSISTED'
    alerts.run(target, '90')
    assert [d.kind for d in alerts.decisions(target)] == ['NO_ALERT', 'NO_ALERT', 'ALREADY_MET']


@pytest.mark.parametrize('revoke_sponsor', [False, True])
def test_only_claim_time_unchanged_beneficiaries_receive_decisions(alerts, monkeypatch, revoke_sponsor):
    from backend.app.providers.amazon.transport import OfflineTransport
    first = alerts.create(); second = alerts.create(product=first.product)
    alerts.run(first, '120'); claim = alerts.claim(first)
    with Session(alerts.w.databases.application) as session:
        sponsor_subscription = session.get(RealCheckJob, claim.job_id).subscription_id
    sponsor = first if first.subscription == sponsor_subscription else second
    non_sponsor = second if sponsor is first else first
    revoked = sponsor if revoke_sponsor else non_sponsor
    late = alerts.create(product=first.product)
    original = OfflineTransport.exchange
    def disable_after_dispatch(transport, request):
        raw = original(transport, request)
        alerts.w.mutate(update(db.User).where(db.User.id == revoked.user).values(status=db.AccountStatus.DISABLED))
        return raw
    monkeypatch.setattr(OfflineTransport, 'exchange', disable_after_dispatch)
    result = execute(alerts.w, claim, alerts.raw(first, '90'))
    if revoke_sponsor:
        assert result.status == 'REJECTED'
        assert len(alerts.decisions(first)) == len(alerts.decisions(second)) == 1
        with Session(alerts.w.databases.application) as session:
            assert session.get(RealCheckJob, claim.job_id).state == 'RECONCILE'
    else:
        assert result.status == 'PERSISTED'
        assert alerts.decisions(sponsor)[-1].kind == 'TARGET_PRICE'
        assert len(alerts.decisions(non_sponsor)) == 1
    assert alerts.decisions(late) == []
    assert alerts.quota.ledger.balance('amazon-scraper-api').used == 10


def test_duplicate_evaluation_in_one_transaction_is_idempotent(alerts, monkeypatch):
    from backend.app.events import tracking_storage
    target = alerts.create(); original = tracking_storage.record_decisions
    def twice(*args):
        assert original(*args) == 1
        assert original(*args) == 0
    monkeypatch.setattr(tracking_storage, 'record_decisions', twice)
    alerts.run(target, '90')
    assert len(alerts.decisions(target)) == 1


@pytest.mark.parametrize('phase', ['before_commit', 'after_commit'])
def test_process_exit_keeps_observation_and_decision_atomic_without_rebilling(alerts, phase):
    from backend.app.database import migrations as m
    target = alerts.create(); alerts.run(target, '120')
    alerts.w.mutate(update(db.UserSubscription).where(db.UserSubscription.id == target.subscription)
        .values(next_check_at=func.now() - text("interval '1 second'")))
    job_id = alerts.w.jobs.admit(target.stream)
    raw = alerts.raw(target, '90').body.decode()
    code = """import os, socket
from backend.app.database import migrations as m
from backend.app.events import tracking_storage
from backend.app.providers.amazon.transport import HTTPResponse, OfflineTransport
from backend.app.real_checks.execution import OfflineCheckExecutor
original_connect=socket.socket.connect
def local_only(sock,address):
    if not isinstance(address,tuple) or address[0] not in {'127.0.0.1','::1','localhost'}: raise RuntimeError('External socket forbidden')
    return original_connect(sock,address)
socket.socket.connect=local_only
target=m.load_target('test','application',env_file=m.ROOT/'.env')
with OfflineCheckExecutor(target,OfflineTransport([HTTPResponse(RAW.encode())])) as executor:
    claim=executor.jobs.claim_execution(lease_seconds=90)
    original=tracking_storage.record_decisions
    def record(*args):
        result=original(*args)
        if PHASE=='before_commit': os._exit(7)
        return result
    tracking_storage.record_decisions=record
    assert executor.run(claim).status=='PERSISTED'
    os._exit(7)
""".replace('RAW', repr(raw)).replace('PHASE', repr(phase))
    result = subprocess.run([sys.executable, '-B', '-c', code], cwd=str(m.ROOT),
        capture_output=True, text=True, timeout=40)
    assert result.returncode == 7
    assert alerts.quota.ledger.balance('amazon-scraper-api').used == 10
    with Session(alerts.w.databases.application) as session:
        observations = session.scalar(select(func.count()).select_from(db.StockCheckAttempt).where(
            db.StockCheckAttempt.stream_id == target.stream))
    rows = alerts.decisions(target)
    if phase == 'after_commit':
        assert observations == len(rows) == 2 and rows[-1].kind == 'TARGET_PRICE'
        assert alerts.w.jobs.admit(target.stream) is None
    else:
        assert observations == len(rows) == 1
        alerts.w.expire(SimpleNamespace(job_id=job_id))
        assert alerts.w.jobs.recover() == {'ready': 0, 'reconcile': 1}
        assert alerts.w.jobs.claim_execution() is None


@pytest.mark.parametrize('target_value,restock', [(Price(Decimal('1'), 'USD', False), True), ('100', True), (None, 1)])
def test_invalid_preference_values_fail_before_any_change(alerts, target_value, restock):
    target = alerts.create(); before = alerts.configure(target)
    with pytest.raises(AuthFailure) as caught:
        alerts.preferences.configure(target.token, target.subscription, target.stream,
                                     target=target_value, restock_enabled=restock)
    assert caught.value.status == 422 and alerts.configure(target) == before


def test_disabled_per_context_preferences_do_not_create_decisions(alerts):
    target = alerts.create(amount=None, restock=False)
    alerts.run(target, None, 'UNAVAILABLE'); alerts.run(target, '90')
    assert alerts.decisions(target) == []
