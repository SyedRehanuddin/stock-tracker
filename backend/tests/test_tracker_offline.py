"""Alert rules and price service answers for the tracker. Nothing leaves this PC."""
from decimal import Decimal as D
import json
import logging

import httpx2
import pytest

from backend.app.tracker import providers
from backend.app.tracker.checker import alert_text, decide
from backend.app.tracker.providers import CheckFailed, Reading

ASIN, PIN = 'B0GQTSHLLR', '700001'
BRIGHT = {'title': 'Earbuds', 'asin': ASIN, 'final_price': 4599, 'initial_price': 5999, 'currency': 'INR',
          'availability': 'In stock', 'rating': 4.2, 'reviews_count': 2313,
          'image_url': 'https://m.media-amazon.com/images/I/a.jpg'}
CLAIR = {'product': {'asin': ASIN, 'title': 'Earbuds', 'price': 4014, 'currency': 'INR', 'original_price': None,
                     'availability': 'In stock', 'delivery_location': f'Kolkata {PIN}'}}
ASA = {'asin': ASIN, 'title': 'Earbuds', 'price': 4013, 'price_buybox': 4013, 'currency': 'INR',
       'stock': 'Only 2 left in stock.', 'delivery_location': {'zip_code': PIN}}


def client(*answers):
    answers, requests = list(answers), []

    def reply(request):
        requests.append(request)
        status, body = answers.pop(0)
        return httpx2.Response(status, json=body)
    made = httpx2.Client(transport=httpx2.MockTransport(reply))
    made.requests = requests
    return made


def seen(price, available=True):
    return Reading('Earbuds', available, None if price is None else D(price))


def rule(price, *, was=True, old='100', alerted=None, target=None, available=True):
    return decide(was_available=was, old_price=old and D(old), alerted_price=alerted and D(alerted),
                  target=target and D(target), seen=seen(price, available))


def test_target_is_announced_once_then_only_for_a_lower_price():
    assert rule('90', target='90').reason == 'At or below your target price'
    assert rule('90', target='90', alerted='90').reason is None
    assert rule('89', target='90', alerted='90').reason == 'At or below your target price'
    assert rule('91', target='90', alerted='90').alerted_price is None  # Reaching it again is news.


def test_stock_changes_and_drops():
    assert rule('100', was=False).reason == 'Back in stock'
    assert rule('80', target='90', alerted='80', was=False).reason == 'At or below your target price'
    assert rule(None, target='90', alerted='80', available=False).alerted_price == D('80')
    assert rule('99').reason == 'Price dropped' and rule('101').reason is None
    assert rule('99', target='50').reason is None
    first = rule('100', was=None, old=None)
    assert first.reason is None


def test_brightdata_answer_and_request():
    http = client((200, [BRIGHT]))
    assert providers.brightdata(http, 'secret', ASIN) == Reading('Earbuds', True, D('4599.00'), D('5999.00'),
        BRIGHT['image_url'], D('4.2'), 2313)
    assert json.loads(http.requests[0].content) == [{'url': f'https://www.amazon.in/dp/{ASIN}'}]
    assert 'secret' not in str(http.requests[0].url)


FLIP = 'itmfb2d6b6ac46c9'
FLIPKART = {'sku': 'FB2D6B6AC46C9', 'name': 'OnePlus Nord Buds 4 Pro', 'brand': 'OnePlus', 'currency': 'INR', 'price': 4599, 'list_price': 4999,
            'average_customer_review': 4.4, 'number_of_customer_reviews': 1147, 'number_of_customer_ratings': 10186, 'availability': 1,
            'image_urls': ['https://rukminim1.flixcart.com/image/1000/1000/a.png?q=90', 'https://rukmini1.flixcart.com/b.jpeg?q=70', 'https://rukmini1.flixcart.com.evil.example/a.png'],
            'features': 'Fast Charging Support, With Deep Bass', 'attributes': [{'key': 'Brand', 'value': 'Model Name'}],
            'breadcrumbs': [{'category': 'Home'}, {'category': 'Audio & Video'}, 'odd']}


def test_flipkart_answer_and_request():
    http = client((200, [FLIPKART]))
    seen = providers.brightdata(http, 'k', FLIP)
    assert seen == Reading('OnePlus Nord Buds 4 Pro', True, D('4599.00'), D('4999.00'), FLIPKART['image_urls'][0], D('4.4'), 10186)
    assert seen.details == {'photos': FLIPKART['image_urls'][:2], 'features': ['Fast Charging Support', 'With Deep Bass'],
                            'brand': 'OnePlus', 'path': ['Audio & Video']}  # Its specifications come mixed up.
    assert http.requests[0].url.params['dataset_id'] == providers.BRIGHTDATA_FLIPKART
    assert json.loads(http.requests[0].content) == [{'url': f'https://www.flipkart.com/product/p/{FLIP}'}]
    # Colours and sizes share an address. The one that was asked for must be the one that comes back.
    blue = client(*[(200, [FLIPKART | {'variant_id': v}]) for v in ('ACCHH98VEHBAHRYH', 'ACCGREYGREYGREYG', None)])
    assert providers.brightdata(blue, 'k', FLIP + '-ACCHH98VEHBAHRYH').code == FLIP + '-ACCHH98VEHBAHRYH'
    assert json.loads(blue.requests[0].content) == [{'url': f'https://www.flipkart.com/product/p/{FLIP}?pid=ACCHH98VEHBAHRYH'}]
    for _ in range(2):
        with pytest.raises(CheckFailed):
            providers.brightdata(blue, 'k', FLIP + '-ACCHH98VEHBAHRYH')
    gone = providers.brightdata(client((200, [FLIPKART | {'availability': 2, 'price': None}])), 'k', FLIP)
    assert gone.available is False and gone.price is None


@pytest.mark.parametrize('change', [{'sku': 'OTHER'}, {'currency': 'USD'}, {'price': None}, {'name': None}, {'availability': 0}, {'availability': None}])
def test_flipkart_answers_that_are_not_clear_are_refused(change):
    with pytest.raises(CheckFailed):
        providers.brightdata(client((200, [FLIPKART | change])), 'k', FLIP)


@pytest.mark.parametrize('odd', [None, -5, 'text', {}, [None], [[]], [{}], 10**30])
def test_odd_flipkart_extras_never_spoil_the_price(odd):
    extras = dict.fromkeys(('image_urls', 'features', 'breadcrumbs', 'brand', 'seller_name', 'number_of_customer_ratings',
                            'average_customer_review'), odd)
    assert providers.brightdata(client((200, [FLIPKART | extras])), 'k', FLIP).price == D('4599.00')


def test_brightdata_waits_for_a_slow_result_without_asking_twice():
    http, waits = client((202, {'snapshot_id': 's_1'}), (202, {'status': 'running'}), (200, [BRIGHT])), []
    assert providers.brightdata(http, 'k', ASIN, wait=waits.append).price == D('4599.00')
    assert [r.method for r in http.requests] == ['POST', 'GET', 'GET'] and len(waits) == 2


@pytest.mark.parametrize('change', [{'asin': 'B000000000'}, {'currency': 'USD'}, {'final_price': None}, {'title': ''},
                                    {'availability': 'See options'}, {'error': 'blocked'}, {'final_price': 'soon'}])
def test_unclear_answers_are_failures_and_never_out_of_stock(change):
    with pytest.raises(CheckFailed):
        providers.brightdata(client((200, [BRIGHT | change])), 'k', ASIN)


def test_out_of_stock_has_no_price():
    item = BRIGHT | {'availability': 'Currently unavailable.', 'final_price': None, 'currency': None}
    result = providers.brightdata(client((200, [item])), 'k', ASIN)
    assert result.available is False and result.price is None


def test_credits_left():
    assert providers.brightdata_credits_left(client((200, {'is_enabled': True, 'left_credits': 12})), 'k') == 12
    assert providers.brightdata_credits_left(client((200, {'is_enabled': False, 'left_credits': 0})), 'k') == 0
    assert providers.brightdata_credits_left(client((403, {})), 'k') is None


def test_pin_services_must_answer_for_the_requested_pin():
    assert providers.clair(client((200, CLAIR)), 'k', ASIN, PIN).price == D('4014.00')
    assert providers.asa(client((200, ASA)), 'k', ASIN, PIN).price == D('4013.00')
    with pytest.raises(CheckFailed):
        providers.clair(client((200, CLAIR)), 'k', ASIN, '110001')
    with pytest.raises(CheckFailed):
        providers.asa(client((200, ASA | {'delivery_location': None})), 'k', ASIN, PIN)


SCRAPEDO = {'asin': ASIN, 'name': 'Earbuds', 'price': 4014, 'list_price': 5999, 'currency': 'INR', 'in_stock': True, 'rating': 4.2,
            'total_ratings': 2313, 'buybox_condition': 'NEW', 'shipping_info': ['FREE delivery Sunday, 27 December. Details', f'Deliver to Kolkata {PIN}\u200c']}


def test_scrapedo_answer_and_request():
    http = client((200, SCRAPEDO))
    assert providers.scrapedo(http, 'k', ASIN, PIN) == Reading('Earbuds', True, D('4014.00'), D('5999.00'), None, D('4.2'), 2313)
    assert dict(http.requests[0].url.params) == {'token': 'k', 'asin': ASIN, 'geocode': 'in', 'zipcode': PIN}
    gone = providers.scrapedo(client((200, SCRAPEDO | {'in_stock': False})), 'k', ASIN, PIN)
    assert gone.available is False and gone.price is None  # It still sends a price for something sold out.


@pytest.mark.parametrize('change', [{'shipping_info': None}, {'shipping_info': []}, {'shipping_info': ['Deliver to Kolkata 1700001', 'Model 700001']}, {'asin': 'B000000000'},
                                    {'in_stock': None}, {'price': None}, {'currency': 'USD'}, {'buybox_condition': 'USED'}])
def test_unclear_scrapedo_answers_are_refused(change):
    with pytest.raises(CheckFailed):
        providers.scrapedo(client((200, SCRAPEDO | change)), 'k', ASIN, PIN)


PID = 'ACCHH98VEHBAHRYH'
SERPAPI = {'product_id': PID, 'title': 'Buds', 'price': '₹4,599', 'extracted_price': 4599, 'extracted_old_price': 4999, 'rating': 4.4,
           'ratings_count': 10186, 'stock': 'In stock', 'deliverable': True}


def serp(change=(), pin=PIN):
    return client((200, {'search_information': {'delivery_zip': pin}, 'product_results': SERPAPI | dict(change)}))


def test_serpapi_answer_and_request():
    http, code = serp(), f'{FLIP}-{PID}'
    assert providers.serpapi(http, 'k', code, PIN) == Reading('Buds', True, D('4599.00'), D('4999.00'), None, D('4.4'), 10186)
    assert dict(http.requests[0].url.params) == {'engine': 'flipkart_product', 'product_id': PID, 'delivery_zip': PIN, 'api_key': 'k'}
    for change in ({'deliverable': False}, {'stock': 'Out of stock'}):
        assert providers.serpapi(serp(change), 'k', code, PIN).available is False
    for wrong in (serp(pin='110001'), serp({'product_id': 'OTHER'}), serp({'deliverable': None}), serp({'stock': None}), serp({'price': '$4'})):
        with pytest.raises(CheckFailed):
            providers.serpapi(wrong, 'k', code, PIN)
    with pytest.raises(CheckFailed):
        providers.serpapi(client(), 'k', FLIP, PIN)  # Without a colour or size nothing is asked.


def test_errors_and_logs_never_show_the_key(caplog):
    caplog.set_level(logging.DEBUG)
    providers.http_client().close()  # Turns off address logging.

    def broken(request):
        raise httpx2.ConnectError(f'failed: {request.url}')
    said = ''
    for ask, code in ((providers.asa, ASIN), (providers.scrapedo, ASIN), (providers.serpapi, f'{FLIP}-{PID}')):
        with httpx2.Client(transport=httpx2.MockTransport(broken)) as http, pytest.raises(CheckFailed) as error:
            ask(http, 'very-secret', code, PIN)
        said += str(error.value)
    providers.asa(client((200, ASA)), 'very-secret', ASIN, PIN)
    assert 'very-secret' not in said + caplog.text


def test_keys_prefer_the_environment_and_skip_blanks(tmp_path):
    file = tmp_path / 'settings.env'
    file.write_text('CLAIR_API_KEY=from-file\nASA_API_KEY=\nBRIGHTDATA_API_KEY=old\n', encoding='utf-8')
    assert providers.load_keys({'BRIGHTDATA_API_KEY': 'new'}, file) == {'CLAIR_API_KEY': 'from-file', 'BRIGHTDATA_API_KEY': 'new'}


def test_message_says_whether_the_pin_was_confirmed():
    text = alert_text('Back in stock', ASIN, 'Earbuds', D('151599'), D('160000'), PIN, False)
    assert 'not confirmed for your PIN (700001)' in text and '₹151,599.00' in text
    assert 'Confirmed for PIN 700001' in alert_text('x', ASIN, 'n', D('1'), None, PIN, True)
