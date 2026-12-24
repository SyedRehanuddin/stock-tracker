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


def test_errors_and_logs_never_show_the_key(caplog):
    caplog.set_level(logging.DEBUG)
    providers.http_client().close()  # Turns off address logging.

    def broken(request):
        raise httpx2.ConnectError(f'failed: {request.url}')
    with httpx2.Client(transport=httpx2.MockTransport(broken)) as http, pytest.raises(CheckFailed) as error:
        providers.asa(http, 'very-secret', ASIN, PIN)
    providers.asa(client((200, ASA)), 'very-secret', ASIN, PIN)
    assert 'very-secret' not in str(error.value) + caplog.text


def test_keys_prefer_the_environment_and_skip_blanks(tmp_path):
    file = tmp_path / 'settings.env'
    file.write_text('CLAIR_API_KEY=from-file\nASA_API_KEY=\nBRIGHTDATA_API_KEY=old\n', encoding='utf-8')
    assert providers.load_keys({'BRIGHTDATA_API_KEY': 'new'}, file) == {'CLAIR_API_KEY': 'from-file', 'BRIGHTDATA_API_KEY': 'new'}


def test_message_says_whether_the_pin_was_confirmed():
    text = alert_text('Back in stock', ASIN, 'Earbuds', D('151599'), D('160000'), PIN, False)
    assert 'not confirmed for your PIN (700001)' in text and '₹151,599.00' in text
    assert 'Confirmed for PIN 700001' in alert_text('x', ASIN, 'n', D('1'), None, PIN, True)
