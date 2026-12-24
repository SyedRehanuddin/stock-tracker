"""Synthetic R1 evidence on guarded PostgreSQL; no provider/network adapter."""
from dataclasses import replace
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import delete, func, select, text
from sqlalchemy.exc import IntegrityError, ProgrammingError
from sqlalchemy.orm import Session

from backend.app import providers as d
from backend.app.database import migrations as m, models

pytestmark = pytest.mark.db_integration
NOW = datetime(2026, 10, 20, tzinfo=UTC)


def evidence(pin=None, provider='synthetic-r2', baseline='1', **changes):
    scope = d.AmazonTrackingScope(d.TrackingMode.GENERAL if pin is None else d.TrackingMode.PIN_SPECIFIC, pin)
    values = dict(identity=d.ProductIdentity('amazon-in', 'B0R2TEST01'),
                  context=d.OfferContext(tracking=scope), provider_id=provider, simulated=False,
                  product_name='Synthetic offline tracking object', availability=d.Availability.AVAILABLE,
                  check_started_at=NOW, check_completed_at=NOW, observed_at=NOW,
                  comparison=d.ComparisonContext(provider, scope, pin, baseline))
    values.update(changes)
    return d.StockResult(**values)


@pytest.fixture
def tracking(db_session):
    from backend.app.observations.tracking import tracking_product
    value = evidence()
    product = tracking_product(value.identity, value.context, value.product_name)
    db_session.add(product)
    db_session.flush()
    return db_session, product, value


def save(session, product, value):
    from backend.app.observations.tracking import save_observation
    return save_observation(session, product.id, value)


def reject(session, statement, params, code='23514'):
    with pytest.raises(IntegrityError) as caught:
        with session.begin_nested():
            session.execute(text(statement), params)
    assert caught.value.orig.sqlstate == code


def test_tracking_table_exists_after_guarded_migration(databases):
    with databases.application.connect() as connection:
        assert connection.scalar(text("SELECT to_regclass('stocktracker.observation_streams') IS NOT NULL"))
        assert m.verify_schema(connection)['revision'] == '20261224_0033'


def test_r1_metadata_round_trip_and_no_events_or_notifications(tracking):
    from backend.app.observations.tracking import restore_observation
    session, product, value = tracking
    metadata = d.ProductMetadata(
        image=d.ProductImage('https://m.media-amazon.com/images/I/synthetic-r2.jpg'),
        reference_price=d.ReferencePrice(d.Price(Decimal('150.00'), 'INR', False), d.ReferencePriceKind.MRP),
        rating=d.CustomerRating(Decimal('4.5'), 123))
    value = replace(value, price=d.Price(Decimal('125.50'), 'INR', False), metadata=metadata)
    row = save(session, product, value)
    session.refresh(row)
    stream = session.get(models.ObservationStream, row.stream_id)
    assert restore_observation(row, stream, product) == value
    assert row.price_amount == Decimal('125.50') and row.reference_price_amount == Decimal('150')
    assert row.mock_sequence is None and row.stream_sequence == 1 and not row.simulated
    assert session.scalar(select(func.count()).select_from(models.StockEvent)) == 0
    assert session.scalar(select(func.count()).select_from(models.NotificationOutbox)) == 0


@pytest.mark.parametrize('state', list(d.Availability))
def test_null_price_and_metadata_round_trip_for_all_states(tracking, state):
    from backend.app.observations.tracking import restore_observation
    session, product, value = tracking
    if state == d.Availability.UNKNOWN:
        value = replace(value, availability=state, observed_at=None, product_name=None,
                        error=d.ProviderError(d.ErrorCode.TIMEOUT, 'FICTIONAL_PRIVATE_DETAIL', True))
    else:
        value = replace(value, availability=state)
    row = save(session, product, value)
    restored = restore_observation(row, session.get(models.ObservationStream, row.stream_id), product)
    assert restored.availability == state and restored.metadata is None and restored.price is None
    assert restored.successful == (state != d.Availability.UNKNOWN)
    assert 'FICTIONAL_PRIVATE_DETAIL' not in (row.error_details or '')


def test_scopes_provider_and_baseline_have_isolated_sequences(tracking):
    from backend.app.observations.tracking import tracking_product
    session, product, value = tracking
    rows = [save(session, product, value), save(session, product, value),
            save(session, product, evidence(provider='synthetic-second')),
            save(session, product, evidence(baseline='2'))]
    for pin in ('560001', '110001'):
        scoped = evidence(pin)
        other = tracking_product(scoped.identity, scoped.context, scoped.product_name)
        session.add(other)
        session.flush()
        rows.append(save(session, other, scoped))
    assert [row.stream_sequence for row in rows] == [1, 2, 1, 1, 1, 1]
    assert len({row.stream_id for row in rows}) == 5
    assert len({row.product_id for row in rows}) == 3


def test_unknown_pin_remains_in_requested_stream_without_verified_location(db_session):
    from backend.app.observations.tracking import tracking_product
    known = evidence('560001')
    product = tracking_product(known.identity, known.context, known.product_name)
    db_session.add(product)
    db_session.flush()
    first = save(db_session, product, known)
    unknown = replace(known, availability=d.Availability.UNKNOWN, observed_at=None,
                      comparison=replace(known.comparison, verified_pin=None),
                      error=d.ProviderError(d.ErrorCode.UNKNOWN_AVAILABILITY, 'No verified location'))
    second = save(db_session, product, unknown)
    third = save(db_session, product, known)
    assert first.stream_id == second.stream_id == third.stream_id
    assert [row.stream_sequence for row in (first, second, third)] == [1, 2, 3]
    assert second.verified_pin is None and third.verified_pin == '560001'


@pytest.mark.parametrize('mutation', [
    "stream_sequence=NULL", "stream_sequence=0", "tracking_context=NULL",
    "tracking_context='PIN:560001'", "verified_pin='560001'", "simulated=true",
    "mock_sequence=1", "source_product_name=NULL", "price_amount=1,price_currency='USD'",
    "reference_price_amount=100", "reference_price_currency='INR'",
    "reference_price_amount=100,reference_price_currency='INR',reference_price_kind='OTHER'",
    "customer_rating=6", "customer_rating='NaN'::numeric", "ratings_count=-1",
    "customer_rating=4,ratings_count=0", "image_url='http://127.0.0.1/private.jpg'",
    "image_url='https://m.media-amazon.com/images/../test.jpg'",
    "availability='UNKNOWN',observed_at=NULL,error_code='TIMEOUT',reference_price_amount=100,reference_price_currency='INR',reference_price_kind='MRP'",
])
def test_database_checks_reject_inconsistent_tracking_evidence(tracking, mutation):
    session, product, value = tracking
    row = save(session, product, value)
    reject(session, 'UPDATE stocktracker.stock_check_attempts SET ' + mutation + ' WHERE id=:id',
           {'id': row.id})


def test_stream_reference_rejects_other_product_or_provider_and_duplicate_sequence(tracking):
    session, product, value = tracking
    first = save(session, product, value)
    second = save(session, product, evidence(provider='synthetic-second'))
    reject(session, 'UPDATE stocktracker.stock_check_attempts SET stream_id=:other,stream_sequence=99 WHERE id=:id',
           {'id': first.id, 'other': second.stream_id}, '23503')
    reject(session, "UPDATE stocktracker.stock_check_attempts SET tracking_context='PIN:560001',verified_pin='560001' WHERE id=:id",
           {'id': first.id}, '23503')
    another = save(session, product, value)
    reject(session, 'UPDATE stocktracker.stock_check_attempts SET stream_sequence=1 WHERE id=:id',
           {'id': another.id}, '23505')


def test_pin_evidence_cannot_be_missing_or_wrong_for_known_stock(db_session):
    from backend.app.observations.tracking import tracking_product
    value = evidence('560001')
    product = tracking_product(value.identity, value.context, value.product_name)
    db_session.add(product)
    db_session.flush()
    row = save(db_session, product, value)
    for mutation in ('verified_pin=NULL', "verified_pin='110001'", "verified_pin='012345'"):
        reject(db_session, 'UPDATE stocktracker.stock_check_attempts SET ' + mutation + ' WHERE id=:id', {'id': row.id})


def test_existing_mock_rows_need_no_stream_or_metadata(graph, db_session):
    _, product, _, _ = graph
    row = models.StockCheckAttempt(product_id=product.id, provider_id='mock-stock', simulated=True,
        availability=d.Availability.UNAVAILABLE, check_started_at=NOW, check_completed_at=NOW,
        observed_at=NOW, mock_sequence=1)
    db_session.add(row)
    db_session.flush()
    assert row.stream_id is None and row.source_product_name is None and row.image_url is None
    reject(db_session, "UPDATE stocktracker.stock_check_attempts SET image_url='https://m.media-amazon.com/images/I/test.jpg' WHERE id=:id", {'id': row.id})


def test_storage_rejects_wrong_identity_context_and_backwards_attempt(tracking):
    session, product, value = tracking
    for wrong in (replace(value, identity=d.ProductIdentity('amazon-in', 'B0R2TEST02')), evidence('560001')):
        with pytest.raises(ValueError):
            save(session, product, wrong)
    save(session, product, value)
    before = replace(value, check_started_at=NOW-timedelta(seconds=1),
                     check_completed_at=NOW-timedelta(seconds=1), observed_at=NOW-timedelta(seconds=1))
    with pytest.raises(ValueError):
        save(session, product, before)


def test_streams_are_immutable_and_application_role_remains_restricted(tracking):
    session, product, value = tracking
    save(session, product, value)
    with pytest.raises(ProgrammingError) as caught:
        with session.begin_nested():
            session.execute(text("UPDATE stocktracker.observation_streams SET baseline_version='rewritten'"))
    assert caught.value.orig.sqlstate == '42501'
    assert not any(session.execute(text('SELECT rolsuper,rolcreatedb,rolcreaterole,rolreplication,rolbypassrls FROM pg_roles WHERE rolname=current_user')).one())


def test_real_attempts_cannot_be_used_to_create_mock_restock_events(tracking):
    session, product, value = tracking
    first = save(session, product, replace(value, availability=d.Availability.UNAVAILABLE))
    second = save(session, product, value)
    reject(session, "INSERT INTO stocktracker.stock_events (id,product_id,event_type,previous_observation_id,triggering_observation_id,previous_sequence,triggering_sequence,simulated) VALUES (:id,:product,'RESTOCK',:previous,:current,1,2,false)",
           {'id': uuid4(), 'product': product.id, 'previous': first.id, 'current': second.id})


def test_original_scope_identity_cannot_be_relabelled_after_stream_creation(tracking):
    session, product, value = tracking
    save(session, product, value)
    reject(session, "UPDATE stocktracker.products SET external_id='B0R2TEST02' WHERE id=:id", {'id': product.id}, '23503')
    reject(session, "UPDATE stocktracker.products SET delivery_region='PIN:560001' WHERE id=:id", {'id': product.id}, '23503')


@pytest.mark.parametrize('selectors', [{'condition': 'new'}, {'seller_id': 'opaque-r2-selector'}])
def test_offer_context_has_distinct_stream_and_preserves_historical_context(tracking, selectors):
    from backend.app.observations.tracking import restore_observation, tracking_product
    session, product, value = tracking
    first = save(session, product, value)
    changed = replace(value, context=replace(value.context, **selectors))
    other = tracking_product(changed.identity, changed.context, changed.product_name)
    session.add(other)
    session.flush()
    second = save(session, other, changed)
    streams = [session.get(models.ObservationStream, row.stream_id) for row in (first, second)]
    assert streams[0].offer_key != streams[1].offer_key
    assert first.stream_sequence == second.stream_sequence == 1
    # Existing opaque offer selectors remain mutable, but never relabel history.
    product.condition = 'used'
    session.flush()
    assert restore_observation(first, streams[0], product) == value
    assert restore_observation(second, streams[1], other) == changed
    third = save(session, product, replace(value, context=replace(value.context, condition='used')))
    assert third.stream_id != first.stream_id and third.stream_sequence == 1


def test_rolled_back_evidence_leaves_no_stream_or_consumed_sequence(tracking):
    session, product, value = tracking
    with session.begin_nested() as transaction:
        save(session, product, value)
        transaction.rollback()
    assert session.scalar(select(func.count()).select_from(models.ObservationStream)) == 0
    assert session.scalar(select(func.count()).select_from(models.StockCheckAttempt)) == 0
    assert save(session, product, value).stream_sequence == 1


def test_inconsistent_offer_snapshot_cannot_be_reused(tracking):
    from backend.app.observations.tracking import _offer_key, restore_observation
    session, product, value = tracking
    stream = models.ObservationStream(product_id=product.id, namespace='amazon-in',
        external_id=value.identity.product_id, tracking_context='GENERAL', simulated=False,
        provider_id=value.provider_id, offer_key=_offer_key(value.context),
        offer_seller_id='inconsistent-opaque-selector', baseline_version='1')
    session.add(stream)
    session.flush()
    with pytest.raises(ValueError, match='offer semantics'):
        save(session, product, value)
    assert session.scalar(select(func.count()).select_from(models.StockCheckAttempt)) == 0
    # Restoration independently verifies the immutable snapshot hash as well.
    row = models.StockCheckAttempt(product_id=product.id, stream_id=stream.id,
        tracking_context='GENERAL', provider_id=value.provider_id, simulated=False)
    with pytest.raises(ValueError, match='provenance'):
        restore_observation(row, stream, product)


def test_concurrent_offline_appends_allocate_one_ordered_stream(databases):
    from backend.app.observations.tracking import tracking_product
    value = evidence()
    product = tracking_product(value.identity, value.context, value.product_name)
    with Session(databases.application) as session, session.begin():
        session.add(product)
        session.flush()
        product_id = product.id

    def append(_):
        with Session(databases.application) as session, session.begin():
            row = save(session, session.get(models.Product, product_id), value)
            return row.stream_id, row.stream_sequence

    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = [pool.submit(append, index) for index in range(4)]
            rows = [future.result(timeout=20) for future in futures]
        assert len({stream for stream, _ in rows}) == 1
        assert sorted(sequence for _, sequence in rows) == [1, 2, 3, 4]
    finally:
        # Delete only this committed synthetic fixture, in dependency order.
        with databases.application.begin() as connection:
            connection.execute(delete(models.StockCheckAttempt).where(models.StockCheckAttempt.product_id == product_id))
            connection.execute(delete(models.ObservationStream).where(models.ObservationStream.product_id == product_id))
            connection.execute(delete(models.Product).where(models.Product.id == product_id))
