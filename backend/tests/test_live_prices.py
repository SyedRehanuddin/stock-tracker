import json
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx2
import pytest

from backend.app.live_prices import MAX_PRODUCTS, ProductError, live_prices_router, save_product
from backend.app.main import create_app


ORIGIN = 'https://localhost:5173'


def client(folder):
    app = FastAPI()
    app.state.browser_settings = SimpleNamespace(origin=ORIGIN)
    app.include_router(live_prices_router(folder))
    return TestClient(app)


def test_products_are_joined_with_latest_price_and_newest_history_first(tmp_path):
    (tmp_path / 'products.json').write_text(json.dumps([
        {'asin': 'B0GQTSHLLR', 'pin': '700001', 'target': '4099'},
        {'asin': 'B0D4NLSP87', 'pin': '700001', 'target': None}]), encoding='utf-8')
    (tmp_path / 'state.json').write_text(json.dumps({'B0GQTSHLLR:700001': {
        'name': 'Earbuds', 'available': True, 'price': '4599', 'alerted_price': None,
        'checked_at': '2026-12-23T18:00:00+00:00'}}), encoding='utf-8')
    (tmp_path / 'history.jsonl').write_text(''.join(json.dumps(
        {'key': 'B0GQTSHLLR:700001', 'checked_at': f'2026-12-23T{hour}:00:00+00:00',
         'available': True, 'price': price}) + '\n' for hour, price in ((15, '4699'), (18, '4599'))), encoding='utf-8')
    (tmp_path / 'settings.env').write_text('CLAIR_API_KEY=secret-key\n', encoding='utf-8')
    response = client(tmp_path).get('/api/live-prices')
    first, second = response.json()
    assert (first['name'], first['price'], first['target']) == ('Earbuds', '4599', '4099')
    assert [row['price'] for row in first['history']] == ['4599', '4699']
    assert second['price'] is None and second['history'] == []
    assert 'secret-key' not in response.text


def test_empty_and_damaged_files(tmp_path):
    assert client(tmp_path).get('/api/live-prices').json() == []
    (tmp_path / 'products.json').write_text('{', encoding='utf-8')
    assert client(tmp_path).get('/api/live-prices').status_code == 503


def change(folder, path='', headers=None, **body):
    return client(folder).post('/api/live-prices' + path, json=body, headers={'Origin': ORIGIN} if headers is None else headers)


def test_products_can_be_added_edited_and_removed(tmp_path):
    link = 'https://www.amazon.in/dp/B0GQTSHLLR'
    assert change(tmp_path, product=link, pin='700001', target='4,099').json()[0]['target'] == '4099'
    change(tmp_path, product='B0D4NLSP87', pin='700001', target='')
    edited = change(tmp_path, product='B0GQTSHLLR', pin='700001', target='3999').json()
    assert [(p['asin'], p['target']) for p in edited] == [('B0GQTSHLLR', '3999'), ('B0D4NLSP87', None)]
    left = change(tmp_path, '/remove', asin='B0GQTSHLLR', pin='700001').json()
    assert [p['asin'] for p in left] == ['B0D4NLSP87']


@pytest.mark.parametrize('body', [
    {'product': 'https://example.com/dp/B0GQTSHLLR', 'pin': '700001'},
    {'product': 'B0GQTSHLLR', 'pin': '12'},
    {'product': 'B0GQTSHLLR', 'pin': '700001', 'target': 'cheap'},
    {'product': 'B0GQTSHLLR', 'pin': '700001', 'target': '-5'},
])
def test_bad_input_is_explained_and_not_saved(tmp_path, body):
    response = change(tmp_path, **body)
    assert response.status_code == 400 and response.json()['detail']
    assert not (tmp_path / 'products.json').exists()


@pytest.mark.parametrize('headers', [{}, {'Origin': 'https://evil.example'},
                                     {'Origin': ORIGIN, 'Sec-Fetch-Site': 'cross-site'}])
def test_other_websites_cannot_change_products(tmp_path, headers):
    assert change(tmp_path, headers=headers, product='B0GQTSHLLR', pin='700001').status_code == 403
    assert not (tmp_path / 'products.json').exists()


def test_short_links_are_opened_only_on_amzn_in(tmp_path):
    asked = []
    def answer(request):
        asked.append(str(request.url))
        return httpx2.Response(301, headers={'Location': 'https://www.amazon.in/dp/B0G2GMN6Y6?ref=x'})
    def http():
        return httpx2.Client(transport=httpx2.MockTransport(answer))
    assert save_product(tmp_path, 'https://amzn.in/d/0dEckGUs', '700001', None, client=http()) == 'B0G2GMN6Y6'
    assert asked == ['https://amzn.in/d/0dEckGUs']
    with pytest.raises(ProductError):
        save_product(tmp_path, 'https://amzn.in.evil.example/d/0dEckGUs', '700001', None, client=http())
    assert len(asked) == 1


def test_there_is_a_product_limit(tmp_path):
    for number in range(MAX_PRODUCTS):
        save_product(tmp_path, f'B00000000{number}', '700001', None)
    with pytest.raises(ProductError, match='up to'):
        save_product(tmp_path, 'B0GQTSHLLR', '700001', None)


def test_the_normal_app_does_not_expose_it():
    assert TestClient(create_app()).get('/api/live-prices').status_code == 404
