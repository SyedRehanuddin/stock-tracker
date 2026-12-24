"""Synthetic native labels are guarded TEST evidence, never real provider calls."""
import asyncio
import json
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from uuid import uuid4
import pytest
from sqlalchemy import delete, select, update, func, text, event
from sqlalchemy.orm import Session
from backend.app.database import models as db
from backend.app.events.tracking_models import TrackingAlertPreference as Preference, TrackingAlertDecision as Decision
from backend.app.events.tracking_preferences import TrackingAlertPreferences
from backend.app.providers import Price
from backend.app.providers.amazon.transport import HTTPResponse
from backend.app.real_checks.models import RealCheckJob as Job
from backend.app.real_checks.provider_execution import ProviderChecks
from backend.app.real_checks.clair_cycles import OfflineClairCycles
from backend.app.real_checks.one_shot import OneShotApproval
from backend.app.real_checks.one_shot_models import ClairOneShotAuthorization as Authorization
from backend.app.real_checks.service import JobDenied
from backend.tests.integration.test_clair_one_shot_postgresql import shot, consent, execute
from backend.tests.integration.test_amazon_onboarding_postgresql import amazon
from backend.tests.integration.test_watchlist_postgresql import watch
from backend.tests.integration.test_provider_quotas_postgresql import quota
from backend.tests.integration.test_clair_usd_postgresql import usd_wire
from backend.tests.integration.test_recurring_checks_postgresql import response, local_database_only

pytestmark = pytest.mark.db_integration


@pytest.fixture
def native(shot, monkeypatch, usd_wire):
    w = shot
    # No credentials/native wire: dedicated test DB + existing OfflineClairHTTP.
    monkeypatch.setattr(ProviderChecks, '_source_origin', lambda _: 'NATIVE_HTTPS')
    from backend.app.quotas import service as quota_service
    idle = quota_service._provider_idle
    monkeypatch.setattr(quota_service, '_provider_idle', lambda s, p, now: idle(s, p, now + timedelta(seconds=90)))
    prefs = TrackingAlertPreferences(w.auth)
    prefs.configure(w.watch.tokens[0], w.sub, w.stream, target=Price(Decimal('4300'), 'INR', False), restock_enabled=True)
    def run(amount=4400, state='AVAILABLE'):
        remaining = 1000000 - w.quota.ledger.balance('clair').used - 11500
        usd_wire[0] = ('X-Balance-Remaining-USD', format(Decimal(remaining)/1000000, 'f'))
        job = w.approve()
        consent(w, job)
        with w.databases.migration.begin() as c:
            c.execute(update(Job).where(Job.id == job).values(source_origin='NATIVE_HTTPS'))
        claim = w.jobs.claim_one_shot(job)
        raw = HTTPResponse(b'{}') if state == 'UNKNOWN' else response(w, w.stream, state)
        if state == 'AVAILABLE':
            payload = json.loads(raw.body); payload['product']['price'] = amount; payload['product']['price_text'] = None
            raw = HTTPResponse(json.dumps(payload).encode())
        outcome = execute(w, claim, raw)
        return outcome, claim
    w.run_native_fixture = run
    try: yield w
    finally:
        with w.databases.migration.begin() as c:
            c.execute(delete(Decision).where(Decision.recipient_id.in_(w.watch.users)))
            c.execute(delete(Preference).where(Preference.recipient_id.in_(w.watch.users)))


def decisions(w):
    with Session(w.databases.application) as s:
        return s.scalars(select(Decision).where(Decision.source_subscription_id == w.sub).order_by(Decision.triggering_sequence)).all()


def test_native_crossing_is_atomic_idempotent_and_never_delivered(native, usd_wire):
    w = native
    assert w.run_native_fixture()[0].status == 'PERSISTED'
    outcome, claim = w.run_native_fixture(4299)
    assert outcome.status == 'PERSISTED'
    assert [d.kind for d in decisions(w)] == ['NO_ALERT', 'TARGET_PRICE']
    assert all(d.origin == 'NATIVE_HTTPS' and not d.delivery_allowed for d in decisions(w))
    assert execute(w, claim, response(w, w.stream)).status == 'NOT_DISPATCHED'
    assert len(decisions(w)) == 2
    with Session(w.databases.application) as s:
        assert s.get(db.UserSubscription, w.sub).status == 'PAUSED'
        assert s.get(db.UserSubscription, w.sub).next_check_at == w.due
        assert s.scalar(select(func.count()).select_from(db.NotificationOutbox)) == 0
        assert s.scalar(select(func.count()).select_from(db.StockEvent)) == 0


@pytest.mark.parametrize('gap', ['UNKNOWN', 'UNAVAILABLE'])
def test_native_gap_and_restock_do_not_skip_evidence(native, usd_wire, gap):
    w = native
    w.run_native_fixture(state=gap)
    w.run_native_fixture(4299)
    assert decisions(w)[-1].kind == ('RESTOCK' if gap == 'UNAVAILABLE' else 'ALREADY_MET')


def test_native_decision_failure_rolls_back_observation_but_not_debit(native, usd_wire):
    w = native
    from backend.app.events import tracking_storage
    original = tracking_storage.record_decisions
    def fail(*args, **kwargs):
        original(*args, **kwargs)
        raise RuntimeError('Synthetic decision rollback')
    from unittest.mock import patch
    with patch.object(tracking_storage, 'record_decisions', fail):
        with pytest.raises(RuntimeError, match='Synthetic decision rollback'): w.run_native_fixture()
    assert decisions(w) == []
    with Session(w.databases.application) as s:
        assert s.scalar(select(func.count()).select_from(db.StockCheckAttempt)) == 0
        from backend.app.quotas.models import ProviderQuotaReservation
        assert s.scalar(select(ProviderQuotaReservation.state)) == 'CHARGED'


def test_private_native_reader_prices_extrema_and_owner_are_isolated(native, usd_wire):
    from backend.app.observations.price_reader import PriceHistoryReader
    from backend.app.observations.price_history import PrivateNativeOrigin
    w = native
    w.run_native_fixture(4400); w.run_native_fixture(4299)
    reader = PriceHistoryReader(w.auth)
    page = reader.history(w.watch.tokens[0], w.sub, w.stream, origin=PrivateNativeOrigin.NATIVE_HTTPS,
        limit=1, max_snapshot_rows=500)
    assert page.extrema.lowest.amount == 4299 and page.extrema.highest.amount == 4400
    assert len(page.points) == 1 and page.next_sequence == 1
    tail = reader.history(w.watch.tokens[0], w.sub, w.stream, origin=PrivateNativeOrigin.NATIVE_HTTPS,
        after_sequence=page.next_sequence, through_sequence=page.snapshot_sequence, max_snapshot_rows=500)
    assert tail.points[0].sequence == 2 and tail.next_sequence is None
    from backend.app.auth.service import AuthFailure
    with pytest.raises(AuthFailure): reader.history(w.watch.tokens[1], w.sub, w.stream,
        origin=PrivateNativeOrigin.NATIVE_HTTPS, max_snapshot_rows=500)


def test_preference_change_during_native_http_fences_decision_snapshot(native, usd_wire, monkeypatch):
    from backend.app.providers.amazon.clair_offline import OfflineClairHTTP
    w = native
    original = OfflineClairHTTP._send_once
    async def changed(*args):
        result = await original(*args)
        TrackingAlertPreferences(w.auth).configure(w.watch.tokens[0], w.sub, w.stream,
            target=Price(Decimal('4400'), 'INR', False), restock_enabled=True)
        return result
    monkeypatch.setattr(OfflineClairHTTP, '_send_once', changed)
    assert w.run_native_fixture(4299)[0].status == 'PERSISTED'
    assert decisions(w) == []


def test_shared_product_does_not_borrow_another_owners_native_preference(native, usd_wire):
    w = native
    second = w.watch.call('post', '/api/watchlist/amazon', who=1,
        json={'input': 'B0GQTSHLLR', 'country': 'in', 'pin': '700001'})
    assert second.status_code == 201
    from uuid import UUID
    other = UUID(second.json()['subscription_id'])
    TrackingAlertPreferences(w.auth).configure(w.watch.tokens[1], other, w.stream,
        target=Price(Decimal('5000'), 'INR', False), restock_enabled=True)
    w.run_native_fixture(4299)
    with Session(w.databases.application) as s:
        rows = s.scalars(select(Decision)).all()
        assert len(rows) == 1 and rows[0].recipient_id == w.watch.users[0]
        assert rows[0].target_price_inr == 4300 and not rows[0].delivery_allowed


def test_private_discovery_and_history_require_cookie_owner_and_trusted_origin(native, usd_wire):
    import secrets
    from fastapi.testclient import TestClient
    from backend.app.main import create_app
    from backend.app.browser.config import BrowserSettings
    from backend.app.browser.security import SESSION_COOKIE
    w = native; w.run_native_fixture(4299)
    origin = 'https://localhost:8443'
    app = create_app(database_settings=w.databases.app_target.settings,
        browser_settings=BrowserSettings(origin, secrets.token_bytes(64)), tracking_preview=True, clair_private=True)
    path = f'/api/watchlist/{w.sub}/clair-private/streams'
    with TestClient(app, base_url=origin, client=('127.0.0.1', 50000)) as client:
        assert client.get(path).status_code == 401
        client.cookies.set(SESSION_COOKIE, w.watch.tokens[0])
        response = client.get(path)
        assert response.status_code == 200 and len(response.json()['items']) == 1
        assert response.json()['automatic_monitoring'] is False
        data = client.get(f'/api/watchlist/{w.sub}/clair-private/history?stream_id={w.stream}')
        assert data.status_code == 200 and data.json()['items'][0]['price']['amount'] == '4299'
        assert all(name not in data.text for name in ('image_url', 'rating', 'claim_digest', 'window_id', 'Bearer'))
        assert client.get(path+'?origin=OFFLINE_FIXTURE').status_code == 422
        assert client.get(path, headers={'Origin': 'https://evil.invalid'}).status_code == 403
        client.cookies.set(SESSION_COOKIE, w.watch.tokens[1])
        assert client.get(path).status_code == 404


def test_fixture_cycles_need_fresh_approval_consent_due_time_and_usd(shot, usd_wire, monkeypatch):
    w = shot; cycles = OfflineClairCycles(w.databases.app_target)
    job = w.approve()
    assert cycles.claim() is None
    consent(w, job)
    claim = cycles.claim(); assert claim and claim.job_id == job
    assert asyncio.run(cycles.execute_fixture(claim, response(w, w.stream))).status == 'PERSISTED'
    with Session(w.databases.application) as s:
        auth = s.get(Authorization, job)
        approval = OneShotApproval(auth.owner_id, auth.subscription_id, w.stream, uuid4(), auth.window_id,
            auth.approval_revision, auth.evidence_id, auth.expires_at)
    with pytest.raises(JobDenied, match='CYCLE_NOT_DUE'): cycles.admit(w.databases.migration_target, approval)
    with w.databases.migration.begin() as c:
        c.execute(update(Job).where(Job.id == job).values(created_at=Job.created_at-text("interval '2 hours'"),
            dispatch_intent_at=Job.dispatch_intent_at-text("interval '2 hours'"),
            finished_at=Job.finished_at-text("interval '2 hours'")))
    next_job = cycles.admit(w.databases.migration_target, approval)
    assert next_job != job and cycles.claim() is None
    consent(w, next_job)
    next_claim = cycles.claim()
    assert next_claim and next_claim.request_id != claim.request_id
    consent(w, next_job, enabled=False)
    assert asyncio.run(cycles.execute_fixture(next_claim, response(w, w.stream))).status == 'NOT_DISPATCHED'


@pytest.mark.parametrize('invalid', ['none', 'revision', 'disabled_owner'])
def test_cycle_claims_reuse_durable_owner_turn_and_exact_contexts(shot, invalid):
    from uuid import UUID
    from backend.app.real_checks.models import RealCheckBeneficiary
    from backend.app.real_checks.one_shot import OneShotConsent
    w = shot; cycles = OfflineClairCycles(w.databases.app_target)
    extra = []
    try:
        first = w.approve(); consent(w, first)
        for who, pin in [(0, '110001'), (1, '560001')]:
            r = w.watch.call('post', '/api/watchlist/amazon', who=who,
                json={'input': 'B0DRD8D59Z', 'country': 'in', 'pin': pin})
            sid = UUID(r.json()['subscription_id'])
            with Session(w.databases.application) as s:
                sub = s.get(db.UserSubscription, sid)
                stream = s.scalar(select(db.ObservationStream.id).where(db.ObservationStream.product_id == sub.product_id))
            job = w.approve(owner_id=w.watch.users[who], subscription_id=sid, stream_id=stream)
            extra.append(job)
            OneShotConsent(w.auth).set(w.watch.tokens[who], sid, job)
        with w.databases.migration.begin() as c:
            if invalid == 'revision': c.execute(update(Authorization).where(Authorization.job_id == first).values(approval_revision=uuid4()))
            elif invalid == 'disabled_owner': c.execute(update(db.User).where(db.User.id == w.watch.users[0]).values(status='DISABLED'))
        first_claim = cycles.claim()
        if invalid == 'disabled_owner':
            assert first_claim.job_id == extra[1]
        elif invalid == 'revision':
            assert first_claim.job_id == extra[0]
            assert cycles.claim().job_id == extra[1]
        else:
            assert first_claim.job_id == first
            second_claim = cycles.claim(); assert second_claim.job_id == extra[1]
            third_claim = cycles.claim(); assert third_claim.job_id == extra[0]
            assert len({first_claim.request_id, second_claim.request_id, third_claim.request_id}) == 3
        assert cycles.claim() is None
    finally:
        with w.databases.migration.begin() as c:
            c.execute(delete(RealCheckBeneficiary).where(RealCheckBeneficiary.job_id.in_(extra)))
            c.execute(delete(Authorization).where(Authorization.job_id.in_(extra)))
            c.execute(delete(Job).where(Job.id.in_(extra)))
