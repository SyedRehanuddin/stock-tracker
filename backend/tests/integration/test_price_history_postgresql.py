"""Guarded local PostgreSQL, synthetic saved evidence, no public API or fetching."""
from datetime import timedelta
from decimal import Decimal
import secrets
import socket
from types import SimpleNamespace

import pytest
from sqlalchemy import delete, event, func, select, text, update
from sqlalchemy.orm import Session

from backend.app.auth.models import AuthSession
from backend.app.auth.security import token_digest
from backend.app.auth.service import AuthFailure, AuthService
from backend.app.database import models as db
from backend.app.observations.price_history import EvidenceOrigin, GapReason
from backend.app.observations.price_reader import PriceHistoryReader
from backend.app.observations.tracking import decode_scope, save_observation
from backend.app.providers import (
    Availability, ComparisonContext, OfferContext, Price, ProductIdentity, ProviderError, ErrorCode,
)
from backend.tests.integration.test_tracking_postgresql import NOW, evidence
from backend.tests.integration.test_real_check_jobs_postgresql import work
from backend.tests.integration.test_recurring_checks_postgresql import recurring, execute, response
from backend.tests.integration.test_provider_quotas_postgresql import quota

pytestmark = pytest.mark.db_integration


@pytest.fixture(autouse=True)
def local_database_only(monkeypatch):
    original = socket.socket.connect
    def connect(sock, address):
        if not isinstance(address, tuple) or address[0] not in {'127.0.0.1', '::1', 'localhost'}:
            pytest.fail('Price-history test attempted an external socket')
        return original(sock, address)
    monkeypatch.setattr(socket.socket, 'connect', connect)


@pytest.fixture
def saved(work):
    sessions, streams, extra_streams = [], [], []
    def token(user):
        value = secrets.token_urlsafe(32)
        with Session(work.databases.application) as session, session.begin():
            now = session.scalar(select(func.clock_timestamp()))
            row = AuthSession(user_id=user, token_digest=token_digest(value), created_at=now,
                              expires_at=now + timedelta(hours=1))
            session.add(row); session.flush(); sessions.append(row.id)
        return value
    def create(**kwargs):
        stream, product = work.stream(**kwargs); streams.append(stream)
        user = work.owner(); subscription = work.subscribe(user, product)
        return SimpleNamespace(stream=stream, product=product, user=user, subscription=subscription, token=token(user))
    def append(target, amount='100', state=Availability.AVAILABLE, **changes):
        with Session(work.databases.application) as session, session.begin():
            stream = session.get(db.ObservationStream, target.stream)
            scope = decode_scope(stream.tracking_context)
            previous = session.scalar(select(func.max(db.StockCheckAttempt.stream_sequence)).where(
                db.StockCheckAttempt.stream_id == target.stream)) or 0
            time = NOW + timedelta(minutes=previous)
            values = dict(identity=ProductIdentity(stream.namespace, stream.external_id),
                context=OfferContext(seller_id=stream.offer_seller_id, condition=stream.offer_condition, tracking=scope),
                comparison=ComparisonContext(stream.provider_id, scope, scope.pin, stream.baseline_version),
                price=Price(Decimal(amount), 'INR', False) if amount is not None else None,
                availability=state, check_started_at=time, check_completed_at=time + timedelta(seconds=10),
                observed_at=time + timedelta(seconds=5))
            if state == Availability.UNKNOWN:
                values.update(price=None, observed_at=None, product_name=None,
                    error=ProviderError(ErrorCode.TIMEOUT, 'Synthetic private failure detail', True))
            values.update(changes)
            row = save_observation(session, target.product, evidence(provider=stream.provider_id,
                baseline=stream.baseline_version, **values))
            return row.id
    reader = PriceHistoryReader(AuthService(lambda: work.databases.application, lambda: None))
    def read(target, **kwargs):
        return reader.history(target.token, target.subscription, target.stream,
            origin=kwargs.pop('origin', EvidenceOrigin.UNVERIFIED), **kwargs)
    try:
        yield SimpleNamespace(w=work, create=create, append=append, read=read, reader=reader,
                              token=token, extra_streams=extra_streams)
    finally:
        with work.databases.migration.begin() as connection:
            connection.execute(delete(AuthSession).where(AuthSession.id.in_(sessions)))
            connection.execute(delete(db.StockCheckAttempt).where(db.StockCheckAttempt.stream_id.in_(streams + extra_streams)))
            connection.execute(delete(db.ObservationStream).where(db.ObservationStream.id.in_(extra_streams)))


def test_empty_and_full_snapshot_extrema_with_decimal_repetitions(saved):
    target = saved.create()
    assert saved.read(target).points == ()
    for value in ['5.123', '0', '5.123', '800']:
        saved.append(target, value)
    page = saved.read(target, limit=2)
    assert [point.price.amount for point in page.points] == [Decimal('5.123'), 0]
    assert page.extrema.lowest.amount == 0 and page.extrema.highest.amount == 800
    assert page.extrema.price_count == page.extrema.observation_count == 4
    assert page.next_sequence == 2 and page.snapshot_sequence == 4 and not page.scope.live_verified


def test_unknown_and_unavailable_gaps_do_not_invent_prices_or_drop_attempts(saved):
    target = saved.create()
    saved.append(target, '100')
    saved.append(target, None, Availability.UNKNOWN)
    saved.append(target, None, Availability.UNAVAILABLE)
    saved.append(target, '90')
    result = saved.read(target)
    assert [v.sequence for v in result.points] == [1, 2, 3, 4]
    assert result.points[1].gap_reason == GapReason.UNKNOWN and result.points[1].observed_at is None
    assert result.points[2].availability == Availability.UNAVAILABLE
    assert result.points[2].gap_reason == GapReason.MISSING_PRICE
    assert result.extrema.price_count == 2 and result.extrema.lowest.amount == 90
    assert 'Synthetic private' not in repr(result)


@pytest.mark.parametrize('which', ['subscription', 'stream', 'admin'])
def test_cross_owner_and_cross_product_lookups_are_indistinguishable_404(saved, which):
    owner = saved.create(); other = saved.create(); saved.append(owner)
    if which == 'admin':
        saved.w.mutate(update(db.User).where(db.User.id == other.user).values(role=db.AccountRole.ADMIN))
    with pytest.raises(AuthFailure) as caught:
        saved.reader.history(other.token, owner.subscription if which != 'stream' else other.subscription,
            owner.stream, origin=EvidenceOrigin.UNVERIFIED)
    assert caught.value.status == 404 and caught.value.detail == 'Watchlist entry not found.'


def test_shared_product_requires_each_current_owner_subscription(saved):
    target = saved.create(); saved.append(target)
    other = saved.w.owner(); subscription = saved.w.subscribe(other, target.product)
    token = saved.token(other)
    result = saved.reader.history(token, subscription, target.stream, origin=EvidenceOrigin.UNVERIFIED)
    assert result.points == saved.read(target).points
    saved.w.mutate(delete(db.UserSubscription).where(db.UserSubscription.id == subscription))
    with pytest.raises(AuthFailure) as caught:
        saved.reader.history(token, subscription, target.stream, origin=EvidenceOrigin.UNVERIFIED)
    assert caught.value.status == 404


@pytest.mark.parametrize('mutation', ['revoked', 'expired', 'disabled', 'missing'])
def test_invalid_current_authentication_fails_closed(saved, mutation):
    target = saved.create(); saved.append(target)
    if mutation == 'disabled':
        saved.w.mutate(update(db.User).where(db.User.id == target.user).values(status=db.AccountStatus.DISABLED))
    elif mutation != 'missing':
        with saved.w.databases.migration.begin() as connection:
            if mutation == 'revoked':
                connection.execute(update(AuthSession).where(AuthSession.user_id == target.user).values(revoked_at=func.clock_timestamp()))
            else:
                connection.execute(update(AuthSession).where(AuthSession.user_id == target.user).values(
                    created_at=func.now() - text("interval '2 hours'"), expires_at=func.now() - text("interval '1 hour'")))
    else:
        target.token = 'synthetic-invalid-token'
    with pytest.raises(AuthFailure) as caught: saved.read(target)
    assert caught.value.status == 401


@pytest.mark.parametrize('change', ['revoke', 'unsubscribe', 'disable'])
def test_authorization_is_revalidated_after_history_query(saved, change):
    target = saved.create(); saved.append(target)
    fired = False
    def intervene(conn, cursor, statement, params, context, many):
        nonlocal fired
        if fired or 'LEFT OUTER JOIN stocktracker.real_check_jobs' not in statement:
            return
        fired = True
        if change == 'revoke':
            saved.w.mutate(update(AuthSession).where(AuthSession.user_id == target.user).values(revoked_at=func.clock_timestamp()))
        elif change == 'disable':
            saved.w.mutate(update(db.User).where(db.User.id == target.user).values(status=db.AccountStatus.DISABLED))
        else:
            saved.w.mutate(delete(db.UserSubscription).where(db.UserSubscription.id == target.subscription))
    engine = saved.w.databases.application
    event.listen(engine, 'after_cursor_execute', intervene)
    try:
        with pytest.raises(AuthFailure) as caught: saved.read(target)
        assert fired and caught.value.status == (404 if change == 'unsubscribe' else 401)
    finally:
        event.remove(engine, 'after_cursor_execute', intervene)


@pytest.mark.parametrize('mode', ['provider', 'baseline', 'pin', 'product', 'offer'])
def test_comparison_dimensions_are_never_merged(saved, mode):
    first = saved.create(); saved.append(first, '100')
    if mode in {'provider', 'baseline'}:
        kwargs = {'product': first.product}
        kwargs.update({'provider': 'other-provider'} if mode == 'provider' else {'baseline': 'other-baseline'})
    elif mode == 'pin':
        kwargs = {'provider': 'clair', 'pin': '700001'}
    elif mode == 'offer':
        # Persist a new stream under changed offer semantics; old stream remains readable.
        saved.w.mutate(update(db.Product).where(db.Product.id == first.product).values(condition='USED'))
        with Session(saved.w.databases.application) as session, session.begin():
            value = evidence(identity=ProductIdentity('amazon-in', session.get(db.Product, first.product).external_id),
                context=OfferContext(condition='USED', tracking=decode_scope('GENERAL')),
                price=Price(Decimal('1'), 'INR', False))
            saved_row = save_observation(session, first.product, value)
            second_stream = saved_row.stream_id
            saved.extra_streams.append(second_stream)
        second = SimpleNamespace(**vars(first)); second.stream = second_stream
        assert saved.read(first).scope.context.condition is None
        assert saved.read(second).scope.context.condition == 'USED'
        assert saved.read(first).extrema.lowest.amount == 100 and saved.read(second).extrema.lowest.amount == 1
        return
    else:
        kwargs = {}
    second = saved.create(**kwargs); saved.append(second, '1')
    assert saved.read(first).extrema.lowest.amount == 100 and saved.read(second).extrema.lowest.amount == 1
    if mode == 'pin':
        assert saved.read(second).scope.context.tracking.pin == '700001'


def test_stable_keyset_snapshot_excludes_concurrent_append(saved):
    target = saved.create()
    for amount in ['100', '90', '80']: saved.append(target, amount)
    first = saved.read(target, limit=2)
    saved.append(target, '1')
    second = saved.read(target, after_sequence=first.next_sequence, through_sequence=first.snapshot_sequence)
    assert [v.sequence for v in second.points] == [3] and second.extrema == first.extrema
    assert saved.read(target).extrema.lowest.amount == 1


def test_invalid_receipt_is_retained_as_gap_without_becoming_an_extremum(saved):
    target = saved.create(); identifier = saved.append(target, '1', observed_at=NOW - timedelta(seconds=1))
    result = saved.read(target)
    assert result.points[0].observation_id == identifier
    assert result.points[0].gap_reason == GapReason.INVALID_EVIDENCE and result.extrema.lowest is None


@pytest.mark.parametrize('kwargs', [{'limit': 0}, {'limit': True}, {'after_sequence': -1},
    {'through_sequence': 99}, {'through_sequence': True}, {'origin': 'live'}])
def test_reader_rejects_invalid_bounds_and_origin(saved, kwargs):
    target = saved.create()
    with pytest.raises(AuthFailure) as caught: saved.read(target, **kwargs)
    assert caught.value.status == 422


def test_reader_transaction_is_read_only_and_does_not_write_or_lock(saved):
    target = saved.create(); saved.append(target)
    seen = []
    def inspect(conn, cursor, statement, params, context, many):
        seen.append(statement)
        if 'LEFT OUTER JOIN stocktracker.real_check_jobs' in statement:
            assert conn.scalar(text('SHOW transaction_read_only')) == 'on'
    engine = saved.w.databases.application
    event.listen(engine, 'before_cursor_execute', inspect)
    try: assert saved.read(target).extrema.price_count == 1
    finally: event.remove(engine, 'before_cursor_execute', inspect)
    assert not any(q.lstrip().upper().startswith(('INSERT', 'UPDATE', 'DELETE')) or 'FOR UPDATE' in q for q in seen)


def test_offline_execution_and_unverified_imports_stay_separate(saved, recurring, quota):
    target = saved.create(); saved.append(target, '1')
    recurring.jobs.admit(target.stream); claim = recurring.jobs.claim_execution()
    assert execute(recurring, claim, response(recurring, target.stream)).status == 'PERSISTED'
    unverified = saved.read(target)
    offline = saved.read(target, origin=EvidenceOrigin.OFFLINE_FIXTURE)
    assert unverified.extrema.lowest.amount == 1 and unverified.extrema.observation_count == 1
    assert offline.extrema.lowest.amount == 4013 and offline.extrema.observation_count == 1
    assert not unverified.scope.live_verified and not offline.scope.live_verified
    with Session(saved.w.databases.application) as session:
        assert session.scalar(select(func.count()).select_from(db.StockEvent)) == 0
        assert session.scalar(select(func.count()).select_from(db.NotificationOutbox)) == 0
