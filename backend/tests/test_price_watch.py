"""Offline tests for tools/price_watch.py: every request is answered in memory."""
from decimal import Decimal
import json
from pathlib import Path

import httpx2
import pytest

from tools import price_watch as watch

FIXTURES = Path(__file__).parent / 'fixtures' / 'amazon'
AVAILABLE = json.loads((FIXTURES / 'clair_available.json').read_text(encoding='utf-8'))
ASIN, PIN = AVAILABLE['query']['asin'], AVAILABLE['query']['zip_code']
SETTINGS = {'CLAIR_API_KEY': 'clair-test', 'TELEGRAM_BOT_TOKEN': 'token-test', 'TELEGRAM_CHAT_ID': '1'}


def answer(price=4014, stock='In stock'):
    payload = json.loads(json.dumps(AVAILABLE))
    payload['product'].update(price=price, availability=stock, original_price=None, original_price_text=None,
                              price_text=None if price is None else f'₹{price:,.2f}')
    return payload


class Internet:
    def __init__(self):
        self.payload, self.clair_status, self.telegram_status = answer(), 200, 200
        self.requests, self.messages = [], []

    def __call__(self, request):
        self.requests.append(request)
        if request.url.host == 'api.clair.im':
            return httpx2.Response(self.clair_status, json=self.payload)
        assert request.url.host == 'api.telegram.org'
        if self.telegram_status == 200:
            self.messages.append(json.loads(request.content)['text'])
        return httpx2.Response(self.telegram_status, json={'ok': self.telegram_status == 200, 'result': {}})


@pytest.fixture
def run(tmp_path):
    internet, lines = Internet(), []
    def check(target=None):
        watch.save_product(tmp_path, ASIN, PIN, None if target is None else Decimal(target))
        with httpx2.Client(transport=httpx2.MockTransport(internet)) as client:
            return watch.check_all(tmp_path, client, SETTINGS, lines.append)
    check.internet, check.lines, check.folder = internet, lines, tmp_path
    return check


def test_target_alert_is_sent_once_and_again_only_for_a_lower_price(run):
    assert run('4500') == 0 and run('4500') == 0
    assert len(run.internet.messages) == 1
    assert '₹4,014.00' in run.internet.messages[0] and ASIN in run.internet.messages[0]
    run.internet.payload = answer(3999)
    run('4500')
    assert len(run.internet.messages) == 2
    request = run.internet.requests[0]
    assert dict(request.url.params) == {'asin': ASIN, 'country': 'in', 'zip_code': PIN}


def test_price_above_target_is_quiet_until_target_is_raised(run):
    run('4000')
    assert run.internet.messages == []
    run('4100')
    assert len(run.internet.messages) == 1


def test_price_can_leave_and_return_to_target(run):
    for price in (4000, 4200, 4000):
        run.internet.payload = answer(price)
        run('4100')
    assert len(run.internet.messages) == 2


def test_failed_alert_is_retried(run):
    run.internet.telegram_status = 500
    assert run('4500') == 1
    assert not (run.folder / 'state.json').exists()
    run.internet.telegram_status = 200
    assert run('4500') == 0 and len(run.internet.messages) == 1


def test_restock_and_price_drop_without_target(run):
    run.internet.payload = answer(None, 'Currently unavailable.')
    run()
    run.internet.payload = answer()
    run()
    run.internet.payload = answer(3500)
    run()
    assert [m.splitlines()[0] for m in run.internet.messages] == ['Back in stock', 'Price dropped']


@pytest.mark.parametrize('change', [
    lambda net: setattr(net, 'clair_status', 429),
    lambda net: setattr(net, 'payload', answer(stock='See all buying options')),
    lambda net: net.payload['product'].update(asin='B000000000'),
])
def test_unclear_answers_never_alert_or_change_state(run, change):
    run()
    before = (run.folder / 'state.json').read_text(encoding='utf-8')
    change(run.internet)
    assert run('9000') == 1
    assert run.internet.messages == [] and 'FAILED' in run.lines[-1]
    assert (run.folder / 'state.json').read_text(encoding='utf-8') == before


def test_repeated_failures_send_one_warning_and_reset_after_success(run):
    run.internet.clair_status = 429
    for _ in range(5):
        assert run() == 1
    assert len(run.internet.messages) == 1 and 'credit is used up' in run.internet.messages[0]
    run.internet.clair_status = 200
    run()
    run.internet.clair_status = 429
    for _ in range(3):
        run()
    assert len(run.internet.messages) == 2


def test_low_stock_line_counts_as_available(run):
    run.internet.payload = answer(stock='Only 2 left in stock - order soon.')
    assert run('4500') == 0 and len(run.internet.messages) == 1


def test_errors_never_show_the_telegram_token(tmp_path, capsys):
    (tmp_path / 'settings.env').write_text(
        'TELEGRAM_BOT_TOKEN=secret-token\nTELEGRAM_CHAT_ID=1\n', encoding='utf-8')
    def broken(request):
        raise httpx2.ConnectError(str(request.url))
    client = httpx2.Client(transport=httpx2.MockTransport(broken))
    assert watch.main(['test-message'], tmp_path, client) == 1
    assert 'secret-token' not in capsys.readouterr().out


def test_missing_settings_create_an_empty_file(tmp_path, capsys):
    assert watch.main(['check'], tmp_path) == 1
    assert 'CLAIR_API_KEY' in capsys.readouterr().out
    assert (tmp_path / 'settings.env').read_text(encoding='utf-8').count('=\n') == 3
