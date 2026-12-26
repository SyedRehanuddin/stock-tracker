"""Closing an account erases the person. Only made-up accounts, on the separate test database."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Event
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import delete, func, select, text

from backend.app.auth.models import AuthRateLimit
from backend.app.auth.recovery_models import AccountEmailProof, RecoveryChallenge
from backend.app.database.base import utc_now
from backend.app.database.models import (
    EmailTestAttempt, NotificationDeliveryAttempt, NotificationOutbox, Product, StockCheckAttempt, StockEvent, TelegramBinding,
    TelegramLinkChallenge, UserSettings, UserSubscription,
)
from backend.app.tracker import limits
from backend.app.tracker.models import TrackerAlert, TrackerItem, TrackerPrice, TrackerUsage
from backend.tests.integration.test_alert_emails_postgresql import box  # noqa: F401
from backend.tests.integration.test_tracker_postgresql import OTHER, world  # noqa: F401

pytestmark = pytest.mark.db_integration
PASSWORD, CHAT, PIN = 'Fictional tracker password 42!', 777000111, '831004'


def close(world, who=0, **body):  # noqa: F811
    return world.client.post('/api/auth/delete-account', headers={'Authorization': 'Bearer ' + world.tokens[who]},
                             json={'current_password': PASSWORD, 'confirmation': 'DELETE'} | body)


def traces(databases, *words):
    """Every table that still holds one of these words in any column."""
    with databases.migration.connect() as c:
        tables = c.scalars(text("select tablename from pg_tables where schemaname='stocktracker'")).all()
        return {t for t in tables for word in words
                if c.scalar(text(f'select count(*) from stocktracker.{t} x where x::text ilike :w'), {'w': f'%{word}%'})}


def used_a_lot(box):  # noqa: F811
    """Someone who used everything there is, next to someone who watches the same product."""
    world = box.world
    mine = world.add(0, target='1000', pin=PIN).json()
    other = world.add(0, product=OTHER).json()
    world.add(1, target='1000')
    world.link(0, CHAT); world.link(1)
    box.turn_on(0)
    world.call('PATCH', '/alerts', json={'lowest': True, 'weekly': True})
    link = world.call('POST', f"/products/{mine['id']}/share").json()['share']
    box.run()
    assert world.call('POST', f"/products/{other['id']}/bought", json={'paid': '1200'}).status_code == 201
    return link


def test_everything_about_the_person_goes_and_the_shared_prices_stay(box):  # noqa: F811
    world = box.world
    link, me, address = used_a_lot(box), str(world.users[0]), box.address()
    names = (me, world.users[0].hex, address, str(CHAT), PIN, link)
    assert {'users', 'tracker_watches', 'tracker_shares', 'tracker_purchases', 'tracker_alerts', 'tracker_choices',
            'tracker_telegram', 'tracker_emails', 'tracker_usage', 'auth_sessions'} <= traces(world.databases, *names)
    prices = world.scalar(select(func.count()).select_from(TrackerPrice))
    box.change(TrackerAlert.__table__.insert().values(user_id=world.users[0], message='Waiting\nOld thing', attempts=0, mail_attempts=0))

    for wrong in ({'current_password': 'not my password'}, {'confirmation': 'DEACTIVATE'}, {'confirmation': 'delete'}):
        assert close(world, **wrong).status_code in (403, 422)
    assert world.call('GET', '/products').status_code == 200

    assert close(world).status_code == 204
    assert traces(world.databases, *names) == set()
    assert world.call('GET', '/products').status_code == 401 and close(world).status_code == 401
    assert world.client.get('/api/tracker/shared/' + link).status_code == 404
    assert world.scalar(select(func.count()).select_from(TrackerPrice)) == prices
    assert world.scalar(select(func.count()).select_from(TrackerItem)) == 2

    # The other person keeps everything, and only they hear about the next price.
    assert len(world.call('GET', '/products', 1).json()['items']) == 1
    box.post.messages.clear(); box.post.mails.clear(); box.post.price = 800
    box.run()
    assert [chat for chat, _ in box.post.messages] == [101] and box.post.mails == []


def test_the_same_address_can_sign_up_again_and_starts_empty(box):  # noqa: F811
    world = box.world
    used_a_lot(box)
    asked = select(TrackerUsage.used).where(TrackerUsage.name.like(f'email-ask:{limits.address(box.address())}:%'))
    assert world.scalar(asked) == 1
    assert close(world).status_code == 204
    details = {'email': box.address(), 'password': PASSWORD}
    joined = world.client.post('/api/auth/register', json=details)
    try:
        assert joined.status_code == 201 and joined.json()['id'] != str(world.users[0])
        world.tokens[0] = world.client.post('/api/auth/login', json=details).json()['access_token']
        listed = world.call('GET', '/products').json()
        assert (listed['items'], listed['telegram_linked'], listed['email_alerts']) == ([], False, False)
        assert world.call('GET', '/bought').json() == [] == world.call('GET', '/updates').json()
        world.call('POST', '/email')
        assert world.scalar(asked) == 2  # Leaving and coming back must not allow more emails to one address.
    finally:
        assert close(world).status_code == 204


@pytest.mark.parametrize('by', ['api.telegram.org', 'api.brevo.com'])
def test_a_message_on_its_way_is_finished_first_and_none_follows(box, by):  # noqa: F811
    world, started, go = box.world, Event(), Event()
    world.add(0, target='1000'); world.add(0, product=OTHER, target='1000')
    if by == 'api.telegram.org':
        world.link(0, CHAT)
    else:
        box.turn_on(0)
    real = type(box.post).__call__

    class Slow(type(box.post)):
        def __call__(self, request):
            if request.url.host == by:
                started.set(); assert go.wait(20)
            return real(self, request)
    box.post.__class__ = Slow
    with ThreadPoolExecutor(2) as pool:
        run = pool.submit(box.run)
        assert started.wait(20)
        closing = pool.submit(close, world)
        with pytest.raises(TimeoutError):
            closing.result(1)
        go.set()
        assert closing.result(20).status_code == 204
        sent = len(box.post.messages) + len(box.post.mails)  # The second one may slip in before the person is locked.
        run.result(20)
    assert sent in (1, 2) and len(box.post.messages) + len(box.post.mails) == sent
    assert traces(world.databases, str(world.users[0]), str(CHAT)) == set()
    box.post.price = 500
    box.run()
    assert len(box.post.messages) + len(box.post.mails) == sent


def test_leaving_during_a_price_check_does_not_spoil_it_for_the_others(box):  # noqa: F811
    world = box.world
    world.add(0, target='1000'); world.add(1, target='1000')
    world.link(0, CHAT); world.link(1)
    real = type(box.post).__call__

    class Leaves(type(box.post)):
        def __call__(self, request):
            if request.url.host == 'api.brightdata.com' and world.call('GET', '/products').status_code == 200:
                assert close(world).status_code == 204
            return real(self, request)
    box.post.__class__ = Leaves
    assert box.run()['checked'] == 1
    assert [chat for chat, _ in box.post.messages] == [101]


def used_the_first_version(connection, users, now):
    """Rows in every old table that can name a person, the same for both people. Returns what both share."""
    def add(model, **values):
        row = {'id': uuid4()} | values if 'id' in model.__table__.c else values
        connection.execute(model.__table__.insert().values(**row))
        return row.get('id')
    product = add(Product, namespace='mock', external_id='SIM-' + uuid4().hex.upper(), display_name='Old product', simulated=True)
    before, after = [add(StockCheckAttempt, product_id=product, simulated=True, provider_id='mock-stock', availability=state, mock_sequence=number,
                         check_started_at=now, check_completed_at=now, observed_at=now) for number, state in ((1, 'UNAVAILABLE'), (2, 'AVAILABLE'))]
    event = add(StockEvent, product_id=product, triggering_observation_id=after, previous_observation_id=before,
                triggering_sequence=2, previous_sequence=1, simulated=True)
    for number, user in enumerate(users, 1):
        add(UserSettings, user_id=user)
        add(AccountEmailProof, user_id=user, email_digest='a' * 64, verified_at=now, origin='OFFLINE_FIXTURE')
        add(RecoveryChallenge, user_id=user, purpose='RESET_PASSWORD', token_digest=uuid4().hex * 2, email_digest='a' * 64, credential_digest='a' * 64,
            origin='OFFLINE_FIXTURE', state='PENDING', created_at=now, expires_at=now + timedelta(minutes=10))
        add(TelegramLinkChallenge, user_id=user, digest=uuid4().hex * 2, created_at=now, expires_at=now + timedelta(minutes=10),
            window_started_at=now, issues=1, state='PENDING')
        binding = add(TelegramBinding, user_id=user, telegram_user=f'TEST_USER_{number}', private_chat=f'TEST_CHAT_{number}', chat_type='private',
                      provenance='TEST_ONLY', proof_update_id=uuid4(), verified_at=now)
        subscription = add(UserSubscription, user_id=user, product_id=product)
        person = {'recipient_id': user, 'product_id': product, 'source_subscription_id': subscription, 'subscription_id': subscription,
                  'event_id': event, 'notification_type': 'RESTOCK', 'created_at': now}
        add(NotificationOutbox, event_key=uuid4().hex, channel='INTERNAL', **person)
        sent = {'state': 'TEST_ACCEPTED', 'attempt_count': 1, 'last_attempted_at': now}
        email = add(NotificationOutbox, event_key=uuid4().hex, channel='EMAIL', email_authorization_id=uuid4(), email_identity_digest='a' * 64,
                    email_verified_at=now, email_consented_at=now, **person, **sent)
        chat = add(NotificationOutbox, event_key=uuid4().hex, channel='TELEGRAM', telegram_binding_id=binding, telegram_authorization_id=uuid4(),
                   telegram_provenance='TEST_ONLY', **person, **sent)
        add(EmailTestAttempt, outbox_id=email, attempt_number=1, attempted_at=now, outcome='TEST_ACCEPTED')
        for job, channel in ((email, 'EMAIL'), (chat, 'TELEGRAM')):
            add(NotificationDeliveryAttempt, outbox_id=job, channel=channel, attempt_number=1, generation=1, claim_digest=uuid4().hex * 2,
                attempted_at=now, completed_at=now, outcome='TEST_ACCEPTED')
    return product


def test_records_of_the_older_parts_go_too(world):  # noqa: F811
    old = {'user_settings', 'account_email_proofs', 'account_recovery_challenges', 'telegram_link_challenges', 'telegram_bindings',
           'user_subscriptions', 'notification_outbox'}
    first, second = str(world.users[0]), str(world.users[1])
    attempts = [select(func.count()).select_from(table) for table in (EmailTestAttempt, NotificationDeliveryAttempt)]
    with world.databases.migration.begin() as c:
        product = used_the_first_version(c, world.users[:2], utc_now())
    try:
        assert old <= traces(world.databases, first) and [world.scalar(count) for count in attempts] == [2, 4]
        theirs = traces(world.databases, second)
        assert close(world).status_code == 204
        assert traces(world.databases, first) == set()
        assert traces(world.databases, second) == theirs and [world.scalar(count) for count in attempts] == [1, 2]
    finally:
        assert close(world, 1).status_code == 204
        with world.databases.migration.begin() as c:
            for table in (StockEvent, StockCheckAttempt):
                c.execute(delete(table).where(table.product_id == product))
            c.execute(delete(Product).where(Product.id == product))


def test_a_failure_in_the_middle_changes_nothing(box, monkeypatch):  # noqa: F811
    world = box.world
    used_a_lot(box)
    before = traces(world.databases, str(world.users[0]))
    monkeypatch.setattr('backend.app.auth.erase.rate_key', lambda *args: 1 / 0)
    assert close(world).status_code >= 500
    assert traces(world.databases, str(world.users[0])) == before


def test_old_counters_are_forgotten_and_current_ones_kept(box):  # noqa: F811
    world, today = box.world, utc_now()
    old, new = f'{today - timedelta(days=5):%Y-%m-%d}', f'{today:%Y-%m-%d}'
    for name in (f'check-now:x:{old}', f'check-now:x:{new}', 'clair:all', 'brightdata:2020-01'):
        box.change(TrackerUsage.__table__.insert().values(name=name, used=1))
    for digest, started in (('a' * 64, today - timedelta(days=5)), ('b' * 64, today)):
        box.change(AuthRateLimit.__table__.insert().values(key_digest=digest, window_started_at=started, attempts=1))
    box.run()
    kept = [f'check-now:x:{new}', 'clair:all', 'brightdata:2020-01']
    assert world.scalar(select(func.count()).select_from(TrackerUsage).where(TrackerUsage.name.in_(kept))) == 3
    assert world.scalar(select(TrackerUsage.used).where(TrackerUsage.name == f'check-now:x:{old}')) is None
    assert world.scalar(select(AuthRateLimit.attempts).where(AuthRateLimit.key_digest == 'a' * 64)) is None
    assert world.scalar(select(AuthRateLimit.attempts).where(AuthRateLimit.key_digest == 'b' * 64)) == 1


def test_records_that_cannot_be_deleted_stop_it_before_anything_is_lost(box, monkeypatch):  # noqa: F811
    """The old private version on a PC keeps its alert decisions for good. The website never writes them."""
    world = box.world
    monkeypatch.setattr('backend.app.auth.erase.TrackingAlertDecision', SimpleNamespace(recipient_id=TrackerAlert.user_id))
    world.add(0, target='1000')
    box.change(TrackerAlert.__table__.insert().values(user_id=world.users[0], message='x', attempts=0, mail_attempts=0))
    answer = close(world)
    assert answer.status_code == 409 and 'Nothing was changed' in answer.json()['detail']
    assert len(world.call('GET', '/products').json()['items']) == 1
