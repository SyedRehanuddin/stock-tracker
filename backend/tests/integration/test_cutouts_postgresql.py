"""Products without their background on the separate test database: what is asked for, stored and shown."""
from datetime import timedelta
import re

from fastapi import Depends
import pytest
from sqlalchemy import delete, func, select, update

from backend.app.database.base import utc_now
from backend.app.tracker import cutout_routes, limits
from backend.app.tracker.models import TrackerCutout, TrackerItem
from backend.app.tracker.routes import service
from backend.tests.integration.test_public_pages_postgresql import front, share  # noqa: F401
from backend.tests.integration.test_tracker_postgresql import KEYS, OTHER, world  # noqa: F401
from backend.tests.test_cutouts import webp

pytestmark = pytest.mark.db_integration
PHOTO, FULL = 'https://m.media-amazon.com/images/I/61aaaaaaaaL._AC_SX300_.jpg', 'https://m.media-amazon.com/images/I/61aaaaaaaaL._SL1500_.jpg'
NEW = 'https://m.media-amazon.com/images/I/61bbbbbbbbL._SL1500_.jpg'


def let_in(tracker=Depends(service)):
    return tracker


@pytest.fixture
def machine(world):  # noqa: F811
    """The GitHub machine, already let in. Who gets in is tested in test_cutouts.py."""
    app = world.client.app
    app.dependency_overrides[cutout_routes.the_machine] = let_in
    world.internet.more = {'image_url': PHOTO}

    class Machine:
        def ask(self):
            answer = world.client.post('/api/tracker/cutouts/next')
            assert answer.status_code == 200
            return answer.json()

        def send(self, item, **result):
            return world.client.post(f"/api/tracker/cutouts/{item['id']}", json={'photo': item['photo'], **result}).status_code

        def change(self, statement):
            with world.databases.application.begin() as c:
                c.execute(statement)

        def later(self, **time):
            self.change(update(TrackerCutout).values(asked_at=utc_now() - timedelta(**time)))
    yield Machine()
    app.dependency_overrides.clear()


def shown(world):  # noqa: F811
    return world.call('GET', '/products').json()['items'][0]['cutout']


def test_a_bought_product_keeps_its_cut_out(world, machine):  # noqa: F811
    watch = world.add().json()
    world.run()
    item, = machine.ask()
    assert machine.send(item, picture=webp()) == 204
    address = shown(world)
    bought = world.call('POST', f"/products/{watch['id']}/bought", json={'paid': '10'}).json()
    changed = world.call('PATCH', '/bought/' + bought['id'], json={'paid': '9'}).json()
    listed, = world.call('GET', '/bought').json()
    assert address and [one['cutout'] for one in (bought, changed, listed)] == [address] * 3
    machine.change(delete(TrackerCutout))
    assert world.call('GET', '/bought').json()[0]['cutout'] is None


def test_a_new_photo_is_cut_out_once_and_shown(world, front, machine):  # noqa: F811
    watch = world.add().json()
    assert machine.ask() == [] and watch['cutout'] is None  # No photo is known before the first check.
    world.run()
    item, = machine.ask()
    assert item['photo'] == FULL and shown(world) is None
    assert machine.ask() == []  # Another run does not take the same work.
    assert machine.send(item, picture=webp()) == 204
    address = shown(world)
    assert re.fullmatch(r'/api/tracker/cutouts/[0-9a-f]{22}\.webp', address)
    picture = front.get(address)
    assert picture.status_code == 200 and picture.headers['content-type'] == 'image/webp' and 'immutable' in picture.headers['cache-control']
    assert front.get(address.replace(address[-27:-5], '0' * 22)).status_code == 404
    code = share(world, watch).json()['share']
    assert front.get('/api/tracker/shared/' + code).json()['product']['cutout'] == address
    machine.later(days=30)
    assert machine.ask() == []
    world.internet.more = {'image_url': PHOTO.replace('_AC_SX300_', '_SS100_')}  # The same photo, written in another way
    world.run()
    assert machine.ask() == [] and shown(world) == address


def test_a_new_photo_hides_the_old_picture_at_once(world, machine):  # noqa: F811
    world.add(); world.run()
    old, = machine.ask()
    machine.send(old, picture=webp())
    assert shown(world)
    world.internet.more = {'image_url': NEW}
    world.run()
    assert shown(world) is None
    new, = machine.ask()
    assert new['photo'] == NEW
    assert machine.send(old, picture=webp()) == 409  # The answer for the old photo comes too late.
    assert shown(world) is None and machine.send(new, picture=webp((200, 300))) == 204 and shown(world)


def test_a_refused_one_is_not_tried_again_until_the_photo_changes(world, machine):  # noqa: F811
    world.add(); world.run()
    item, = machine.ask()
    for wrong in ({}, {'picture': webp(), 'refused': 'half see-through'}, {'refused': '<b>'}, {'picture': 'x'}):
        assert machine.send(item, **wrong) == 422
    assert machine.send(item, refused='half see-through') == 204
    machine.later(days=90)
    assert machine.ask() == [] and shown(world) is None
    world.internet.more = {'image_url': NEW}
    world.run()
    assert [found['photo'] for found in machine.ask()] == [NEW]


def test_no_answer_is_tried_three_times_and_then_once_a_week(world, machine):  # noqa: F811
    world.add(); world.run()
    for _ in range(3):
        assert len(machine.ask()) == 1 and machine.ask() == []
        machine.later(hours=2)
    assert machine.ask() == []
    machine.later(days=7)
    assert len(machine.ask()) == 1


def test_only_products_somebody_watches_and_a_few_a_day(world, machine, monkeypatch):  # noqa: F811
    mine = world.add().json(); world.add(product=OTHER)
    world.run()
    monkeypatch.setattr(limits, 'CUTOUTS_PER_DAY', 1)
    assert len(machine.ask()) == 1 and machine.ask() == []
    monkeypatch.setattr(limits, 'CUTOUTS_PER_DAY', 9)
    machine.change(delete(TrackerCutout))
    world.call('DELETE', '/products/' + mine['id'])
    assert len(machine.ask()) == 1


def test_the_picture_goes_with_the_product(world, machine):  # noqa: F811
    world.add(); world.run()
    machine.send(machine.ask()[0], picture=webp())
    machine.change(delete(TrackerItem))
    assert world.scalar(select(func.count()).select_from(TrackerCutout)) == 0


def test_a_new_product_starts_the_machine_at_once(world, machine, monkeypatch):  # noqa: F811
    github = lambda: [request for request in world.internet.requests if request.url.host == 'api.github.com']  # noqa: E731
    check = lambda watch: world.call('POST', f"/products/{watch['id']}/check").status_code  # noqa: E731
    mine = world.add().json()
    assert check(mine) == 200 and github() == []  # Without the key only the schedule starts it.
    world.client.app.state.tracker_keys = KEYS | {'GITHUB_START_KEY': 'start-only'}
    assert check(mine) == 200
    asked, = github()
    assert asked.url.path == '/repos/SyedRehanuddin/StockTracker-V2/actions/workflows/cut-outs.yml/dispatches'
    assert asked.headers['authorization'] == 'Bearer start-only' and asked.content == b'{"ref":"main"}'
    machine.send(machine.ask()[0], picture=webp())
    assert check(mine) == 200 and len(github()) == 1  # Nothing new, so nothing is started.
    # Somebody adds a product whose photo is known already, so no first price check follows.
    assert world.call('DELETE', f"/products/{mine['id']}").status_code == 204
    machine.change(delete(TrackerCutout))
    assert world.add().status_code == 201 and len(github()) == 2
    monkeypatch.setattr(limits, 'CUTOUT_STARTS_PER_DAY', 2)
    assert check(world.add(product=OTHER).json()) == 200 and len(github()) == 2
