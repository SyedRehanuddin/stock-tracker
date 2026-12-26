"""Products without their background: which photo, which picture, and who may bring one. No database, no internet."""
import base64
from io import BytesIO
import json
from time import time

from cryptography.hazmat.primitives.asymmetric import rsa
import httpx2
import jwt
from PIL import Image
import pytest

from backend.app.auth.service import AuthFailure
from backend.app.tracker import cutout_routes, cutouts
from backend.tests.test_hosted import SITE, client, pages  # noqa: F401

KEY, OTHER_KEY = (rsa.generate_private_key(public_exponent=65537, key_size=2048) for _ in range(2))
FULL = 'https://m.media-amazon.com/images/I/61wdrz1rzKL._SL1500_.jpg'


def webp(size=(300, 200), mode='RGBA', **options):
    file = BytesIO()
    Image.new(mode, size).save(file, 'WEBP', **options)
    return base64.b64encode(file.getvalue()).decode()


@pytest.mark.parametrize('url', [FULL, 'https://m.media-amazon.com/images/I/61wdrz1rzKL.jpg', 'https://m.media-amazon.com/images/I/61wdrz1rzKL._AC_SX679_.jpg',
                                 'https://images-eu.ssl-images-amazon.com/images/I/61wdrz1rzKL._SS360_CR-220,0,800,360_.jpg'])
def test_one_photo_has_one_address(url):
    assert cutouts.source(url) == FULL


def test_flipkart_photos_are_read_in_full_size_too():
    full = 'https://rukminim2.flixcart.com/image/1500/1500/xif0q/keyboard/a/b/c/x-original-imah.jpeg?q=90'
    for url in ('https://rukminim1.flixcart.com/image/416/416/xif0q/keyboard/a/b/c/x-original-imah.jpeg?q=70&crop=false',
                'https://rukminim2.flixcart.com/image/{@width}/{@height}/xif0q/keyboard/a/b/c/x-original-imah.jpeg?q={@quality}',
                'https://rukminim2.flixcart.com/image/xif0q/keyboard/a/b/c/x-original-imah.jpeg'):
        assert cutouts.source(url) == full


@pytest.mark.parametrize('url', [None, '', 'http://m.media-amazon.com/images/I/61wdrz1rzKL.jpg', 'https://example.com/images/I/61wdrz1rzKL.jpg',
    'https://m.media-amazon.com@example.com/images/I/61wdrz1rzKL.jpg', 'https://rukminim2.flixcart.com/image/1/1/../../x/secret.jpeg',
    'https://rukminim2.flixcart.com:99/image/1/1/abcdefgh.jpeg', 'https://[', 'https://m.media-amazon.com/images/I/61wdrz1rzKL.jpg?x=1', 'x' * 3000])
def test_anything_else_is_not_a_photo(url):
    assert cutouts.source(url) is None


def test_only_a_see_through_webp_of_a_fair_size_is_a_picture():
    assert cutouts.checked(webp()).startswith(b'RIFF')
    noise = base64.b64encode(b'RIFF' + b'x' * 400).decode()
    png = BytesIO(); Image.new('RGBA', (50, 50)).save(png, 'PNG')
    for wrong in (webp((1001, 20)), webp((300, 4)), webp(mode='RGB'), noise, 'not base64', '', base64.b64encode(png.getvalue()).decode(),
                  webp(save_all=True, append_images=[Image.new('RGBA', (300, 200), 'red')])):
        with pytest.raises(AuthFailure) as error:
            cutouts.checked(wrong)
        assert error.value.status == 422


@pytest.fixture
def github(monkeypatch):
    """GitHub's own list of public keys, and a way to sign as GitHub."""
    asked, public = [], {**json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key())), 'kid': 'one', 'use': 'sig', 'alg': 'RS256'}

    def answer(request):
        asked.append(str(request.url))
        return httpx2.Response(200, json={'keys': [public]})
    monkeypatch.setattr(cutout_routes, 'keys', cutout_routes.Keys())

    def sign(key=KEY, kid='one', algorithm='RS256', **changed):
        claims = {'iss': cutout_routes.ISSUER, 'aud': SITE, 'iat': int(time()), 'exp': int(time()) + 300, 'workflow_ref': cutout_routes.WORKFLOW}
        return jwt.encode({k: v for k, v in (claims | changed).items() if v is not None}, key, algorithm, headers={'kid': kid})
    sign.asked, sign.http = asked, lambda: httpx2.Client(transport=httpx2.MockTransport(answer))
    return sign


@pytest.fixture
def web(pages, github):  # noqa: F811
    app, web = client(pages)
    app.app.state.tracker_client = github.http()
    app.app.dependency_overrides[cutout_routes.service] = lambda: cutout_routes.Service(None, app.app.state)
    return web


def ask(web, token=None, path='next', **options):
    return web.post('/api/tracker/cutouts/' + path, headers={'Authorization': 'Bearer ' + token} if token else {}, **options)


def passes(web, token):
    """401 is the token. Anything after it needs the database, which this test does not have."""
    try:
        return ask(web, token).status_code != 401
    except AttributeError:
        return True


def test_only_our_own_workflow_gets_in(web, github):
    assert passes(web, github())
    now = int(time())
    for wrong in (None, 'x', github(OTHER_KEY), github(kid='two'), github(aud='https://example.com'), github(iss='https://example.com'),
                  github(exp=now - 60), github(exp=None), github(aud=None), github(workflow_ref=None),
                  github(workflow_ref=cutout_routes.WORKFLOW.replace('main', 'other')),
                  github(workflow_ref='someone/' + cutout_routes.WORKFLOW.split('/', 1)[1]),
                  jwt.encode({'aud': SITE}, 'k' * 40, 'HS256', headers={'kid': 'one'}), jwt.encode({'aud': SITE}, None, 'none', headers={'kid': 'one'})):
        assert not passes(web, wrong), wrong


def test_github_is_not_asked_again_for_every_request(web, github):
    for _ in range(5):
        passes(web, github()); passes(web, github(kid='two'))
    assert github.asked == [cutout_routes.ISSUER + '/.well-known/jwks']


def test_the_front_door_lets_a_picture_in_but_nothing_larger(web):
    path = '00000000-0000-4000-8000-000000000000'
    assert ask(web, path=path, content=b'x' * 300_000).status_code == 401
    assert ask(web, path=path, content=b'x' * 400_000).status_code == 413
    assert web.get('/api/tracker/cutouts/next').status_code == 404
    assert web.get('/api/tracker/cutouts/' + 'g' * 22 + '.webp').status_code == 404
