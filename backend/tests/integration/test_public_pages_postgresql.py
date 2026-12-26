"""Public pages on the separate test database: who can make one, what it shows, and when it stops."""
import re

import pytest
from sqlalchemy import func, select, update
from starlette.testclient import TestClient

from backend.app import hosted
from backend.app.database.models import AccountStatus, User
from backend.app.tracker.models import TrackerItem, TrackerShare
from backend.tests.integration.test_tracker_postgresql import ASIN, OTHER, PIN, world  # noqa: F401

pytestmark = pytest.mark.db_integration
SITE = 'https://example.onrender.com'
MORE = {'buybox_seller': 'Cocoblu Retail', 'delivery': ['FREE delivery to Kolkata'], 'features': ['Loud'],
        'variations': [{'asin': OTHER, 'name': 'Red'}, {'asin': ASIN, 'name': 'Black'}]}


@pytest.fixture
def front(world, tmp_path, monkeypatch):
    """The real front door over the test database."""
    (tmp_path / 'index.html').write_text('<html><head><meta name="description" content="Home"><title>BuyYet</title></head></html>')
    monkeypatch.setattr(hosted.SharedEngine, '__call__', lambda self: world.databases.application)
    app = hosted.create({'RENDER_EXTERNAL_URL': SITE}, tmp_path)
    return TestClient(app, base_url=SITE.replace('https', 'http'), headers={'x-forwarded-proto': 'https'})


def share(world, watch, who=0, method='POST'):
    return world.call(method, f"/products/{watch['id']}/share", who)


def test_a_link_shows_the_product_and_nothing_about_its_owner(world, front):
    world.internet.more = MORE
    watch = world.add(target='777', pin=PIN).json()
    world.add(product=OTHER)
    assert watch['share'] is None
    world.run()
    code = share(world, watch).json()['share']
    assert re.fullmatch('[A-Za-z0-9]{22}', code)
    asked = len(world.internet.requests)
    data, page, picture = (front.get(path) for path in (f'/api/tracker/shared/{code}', f'/p/{code}', f'/p/{code}.png'))
    assert [r.status_code for r in (data, page, picture)] == [200, 200, 200]
    assert set(data.json()) == {'product', 'points', 'details', 'lines'}
    assert set(data.json()['product']) == {'asin', 'name', 'image_url', 'cutout', 'price', 'list_price', 'available', 'rating',
                                           'ratings_count', 'checked_at', 'lowest', 'highest', 'shops'}
    assert data.json()['product']['price'] == '1000.00' and len(data.json()['points']) == 1
    assert data.json()['details']['seller'] == 'Cocoblu Retail' and data.json()['details']['features'] == ['Loud']
    assert picture.headers['content-type'] == 'image/png' and picture.content.startswith(b'\x89PNG')
    assert f'content="{SITE}/p/{code}.png?v=' in page.text and 'Test product: ₹1,000' in page.text and 'content="Home"' not in page.text
    seen = re.sub(r'\?v=\d+|\d{4}-\d\d-\d\dT[\d:.]+', '', data.text + page.text)  # A time can hold any three digits.
    assert 'checked_at' in seen and '.png' in seen
    for private in ('777', PIN, 'Kolkata', OTHER, watch['id'], world.users[0].hex, str(world.users[0]), 'fictional-tracker'):
        assert private not in seen
    assert front.head(f'/p/{code}').status_code == 200
    assert len(world.internet.requests) == asked  # Nobody was asked for a price, so no credit was used.


def test_only_the_owner_makes_and_stops_it_and_a_stopped_link_stays_dead(world, front):
    watch = world.add().json()
    theirs = world.add(1).json()
    assert share(world, watch, 1).status_code == share(world, watch, 1, 'DELETE').status_code == 404
    assert world.client.post(f"/api/tracker/products/{watch['id']}/share").status_code == 401
    first = share(world, watch).json()['share']
    assert share(world, watch).json()['share'] == first  # Asking again changes nothing.
    assert share(world, theirs, 1).json()['share'] != first
    assert world.call('GET', '/products').json()['items'][0]['share'] == first
    assert share(world, watch, method='DELETE').json()['share'] is None
    second = share(world, watch).json()['share']
    assert second != first
    assert front.get(f'/api/tracker/shared/{first}').status_code == 404
    page, picture = front.get(f'/p/{first}'), front.get(f'/p/{first}.png')  # Chat apps only show these when they answer normally.
    assert page.status_code == picture.status_code == 200 and 'Test product' not in page.text and first not in page.text
    assert picture.content == front.get('/p/gone.png').content != front.get(f'/p/{second}.png').content
    assert front.get(f'/p/{second}').status_code == 200


def test_it_ends_with_the_product_or_the_account(world, front):
    mine, theirs = world.add().json(), world.add(1).json()
    one, two = share(world, mine).json()['share'], share(world, theirs, 1).json()['share']
    assert world.call('DELETE', '/products/' + mine['id']).status_code == 204
    assert front.get(f'/api/tracker/shared/{one}').status_code == 404 and front.get(f'/api/tracker/shared/{two}').status_code == 200
    with world.databases.application.begin() as c:
        c.execute(update(User).where(User.id == world.users[1]).values(status=AccountStatus.DISABLED))
    assert front.get(f'/api/tracker/shared/{two}').status_code == 404 and 'Link not working' in front.get(f'/p/{two}').text
    assert world.scalar(select(func.count()).select_from(TrackerShare)) == 1


def test_a_product_without_a_price_and_wrong_links_still_give_a_page(world, front):
    code = share(world, world.add().json()).json()['share']
    page = front.get(f'/p/{code}')
    assert page.status_code == 200 and 'No price yet' in page.text and front.get(f'/p/{code}.png').status_code == 200
    with world.databases.application.begin() as c:
        c.execute(update(TrackerItem).values(name='"><script>alert(1)</script>'))
    assert '<script' not in front.get(f'/p/{code}').text
    for wrong in (code[:-1], code + '.', 'a' * 22, 'x', code.swapcase()):
        page = front.get(f'/p/{wrong}')
        assert page.status_code == 200 and 'Link not working' in page.text and 'noindex' in page.text
        assert f'content="{SITE}/p/gone.png"' in page.text
    assert front.get('/p/' + 'a' * 81).status_code == 404 and front.post(f'/p/{code}').status_code == 404


def test_the_page_opens_even_when_the_database_does_not(front, monkeypatch, capsys):
    def broken(self):
        raise RuntimeError('private details')
    monkeypatch.setattr(hosted.SharedEngine, '__call__', broken)
    page = front.get('/p/' + 'a' * 22)
    assert page.status_code == 503 and '<title>BuyYet</title>' in page.text
    assert 'private details' not in page.text + capsys.readouterr().out
