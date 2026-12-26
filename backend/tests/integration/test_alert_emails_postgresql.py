"""Price alerts by email on the separate test database, with a made-up Brevo."""
from datetime import timedelta
import json
import re
from uuid import uuid4

import httpx2
import pytest
from sqlalchemy import delete, select, update

from backend.app import mail
from backend.app.auth.models import AuthRateLimit
from backend.app.browser.config import BrowserSettings
from backend.app.database.base import utc_now
from backend.app.database.models import AccountStatus, User
from backend.app.tracker import emails, limits
from backend.app.tracker.checker import Checker
from backend.app.tracker.models import TrackerAlert, TrackerEmail, TrackerItem
from backend.tests.integration.test_tracker_postgresql import ASIN, KEYS, Internet, world  # noqa: F401

pytestmark = pytest.mark.db_integration
SITE = BrowserSettings('https://localhost:5173', b'k' * 40)
WITH_MAIL = KEYS | {'BREVO_API_KEY': 'b', 'MAIL_FROM': 'site@example.com'}


class Post(Internet):
    def __init__(self):
        super().__init__()
        self.mails, self.mail_works = [], True

    def __call__(self, request):
        if request.url.host != 'api.brevo.com':
            return super().__call__(request)
        if not self.mail_works:
            return httpx2.Response(500, json={})
        self.mails.append(json.loads(request.content))
        return httpx2.Response(201, json={'messageId': '<1>'})


class Box:
    def __init__(self, world):
        self.world, self.post = world, world.internet

    def address(self, who=0):
        return f'fictional-tracker-{self.world.users[who].hex}@example.com'

    def follow(self, action, code=None):
        """Press the button on the page that a link in the newest email opens. Nobody is signed in."""
        client = self.world.client
        code = code or re.search(rf'{SITE.origin}/#/email/{action}/([A-Za-z0-9_-]+)"', self.post.mails[-1]['htmlContent'])[1]
        proof = client.get(SITE.origin + '/api/browser/auth/csrf', headers={'Origin': SITE.origin, 'X-StockTracker-CSRF': 'bootstrap'})
        assert proof.status_code == 200
        return client.post(f'{SITE.origin}/api/browser/auth/email/{action}', json={'code': code},
                           headers={'Origin': SITE.origin, 'X-CSRF-Token': proof.json()['csrf_token']}).status_code

    def turn_on(self, who=0):
        answer = self.world.call('POST', '/email', who)
        assert answer.status_code == 200, answer.text
        if answer.json()['asked']:
            assert self.follow('confirm') == 204
        self.post.mails.clear()

    def is_on(self, who=0):
        return self.world.call('GET', '/products', who).json()['email_alerts']

    def run(self):
        with self.world.databases.application.begin() as c:
            c.execute(update(TrackerItem).values(next_check_at=utc_now() - timedelta(minutes=1)))
        return Checker(self.world.databases.application, self.world.http, WITH_MAIL, site=SITE, out=self.world.lines.append).run()

    def change(self, statement):
        with self.world.databases.application.begin() as c:
            c.execute(statement)


@pytest.fixture
def box(world):  # noqa: F811
    post = Post()
    client = httpx2.Client(transport=httpx2.MockTransport(post))
    state = world.client.app.state
    state.tracker_client, state.tracker_keys, state.browser_settings = client, WITH_MAIL, SITE
    world.internet, world.http = post, client
    with world.databases.application.begin() as c:
        before = set(c.scalars(select(AuthRateLimit.key_digest)))
    try:
        yield Box(world)
    finally:
        client.close()
        with world.databases.application.begin() as c:
            c.execute(delete(TrackerEmail))
            c.execute(delete(AuthRateLimit).where(AuthRateLimit.key_digest.not_in(before)))


def test_nothing_is_emailed_before_the_address_is_confirmed(box):
    box.world.add(target='1000')
    assert box.world.call('POST', '/email').json() == {'on': False, 'asked': True}
    assert [m['to'] for m in box.post.mails] == [[{'email': box.address()}]] and not box.is_on()
    assert box.run()['emails_sent'] == 0 and len(box.post.mails) == 1
    assert box.follow('confirm') == 204 and box.is_on()


def test_an_email_alone_is_enough_and_says_what_telegram_says(box):
    box.world.add(target='1000'); box.turn_on()
    result = box.run()
    assert (result['alerts_sent'], result['emails_sent'], result['emails_waiting']) == (0, 1, 0)
    sent = box.post.mails[0]
    assert sent['subject'] == 'Buy it: Test product, ₹1,000' and sent['to'] == [{'email': box.address()}]
    for words in ('Price: <b>₹1,000</b>', 'Exactly at your target of ₹1,000', f'href="https://www.amazon.in/dp/{ASIN}"', '/#/products/'):
        assert words in sent['htmlContent']
    saved = next(u for u in box.world.call('GET', '/updates').json() if u['kind'] == 'alert')
    assert (saved['text'], saved['status'], saved['by']) == ('At or below your target price', 'sent', ['email']) and saved['product_id']
    assert box.run()['emails_sent'] == 0


def test_telegram_and_email_do_not_wait_for_each_other(box):
    box.world.add(target='1000'); box.world.link(); box.turn_on()
    box.post.telegram_works = False
    result = box.run()
    assert (result['alerts_waiting'], result['emails_sent']) == (1, 1)
    box.post.telegram_works = True
    result = box.run()
    assert (result['alerts_sent'], result['emails_sent']) == (1, 0) and len(box.post.mails) == 1
    box.post.mail_works, box.post.price = False, 900
    result = box.run()
    assert (result['alerts_sent'], result['emails_waiting']) == (1, 1)
    box.post.mail_works = True
    result = box.run()
    assert (result['alerts_sent'], result['emails_sent']) == (0, 1)
    assert next(u for u in box.world.call('GET', '/updates').json() if u['kind'] == 'alert')['by'] == ['telegram', 'email']


def test_check_now_emails_too(box):
    watch = box.world.add(target='1000').json()['id']; box.turn_on()
    assert box.world.call('POST', f'/products/{watch}/check').status_code == 200 and len(box.post.mails) == 1


def test_the_stop_link_works_without_signing_in_and_only_stops(box):
    box.world.add(target='1000'); box.turn_on(); box.run()
    code = re.search(r'/#/email/stop/([A-Za-z0-9_-]+)"', box.post.mails[0]['htmlContent'])[1]
    assert box.follow('confirm', code) == 400
    assert box.follow('stop', code) == 204 and not box.is_on()
    box.post.price = 900
    assert box.run()['emails_sent'] == 0
    assert box.world.call('POST', '/email').json() == {'on': True, 'asked': False}  # Confirmed before, so no new link.
    assert box.world.call('DELETE', '/email').status_code == 204 and not box.is_on()


def test_links_that_ended_or_belong_to_nobody_are_refused(box):
    user, address, key = box.world.users[0], box.address(), SITE.csrf_key
    day_ago = utc_now().timestamp() - 24 * 3600 - 1
    for code in ('x', 'A' * 75, emails.make_code(key, 'confirm', user, address, now=day_ago),
                 emails.make_code(key, 'confirm', user, 'other@example.com'), emails.make_code(b'z' * 40, 'confirm', user, address),
                 emails.make_code(key, 'stop', user, address), emails.make_code(key, 'confirm', uuid4(), address)):
        assert box.follow('confirm', code) == 400
    box.change(update(User).where(User.id == user).values(status=AccountStatus.DISABLED))
    assert box.follow('confirm', emails.make_code(key, 'confirm', user, address)) == 400
    assert box.world.scalar(select(TrackerEmail.user_id)) is None


def test_old_alerts_paused_products_and_closed_accounts_send_no_email(box):
    watch = box.world.add(target='1000').json()['id']; box.world.link()
    box.run()  # Alerted by Telegram before emails were turned on.
    box.turn_on()
    assert box.run()['emails_sent'] == 0
    box.world.call('PATCH', f'/products/{watch}', json={'paused': True})
    box.change(TrackerAlert.__table__.insert().values(id=uuid4(), user_id=box.world.users[0],
        message=f'Price dropped\nTest product\nPrice: ₹900.00\nhttps://www.amazon.in/dp/{ASIN}'))
    assert box.run()['emails_sent'] == 0
    box.world.call('PATCH', f'/products/{watch}', json={'paused': False})
    box.change(update(User).where(User.id == box.world.users[0]).values(status=AccountStatus.DISABLED))
    assert box.run()['emails_sent'] == 0 and box.post.mails == []


def test_alerts_leave_emails_for_forgotten_passwords(box, monkeypatch):
    box.world.add(target='1000'); box.turn_on()
    monkeypatch.setattr(limits, 'ALERT_MAILS_PER_DAY_ALL', 0)  # The address check did not come out of this part.
    monkeypatch.setattr(limits, 'ADDRESS_CHECKS_PER_DAY_ALL', 1)
    result = box.run()
    assert (result['emails_sent'], result['emails_waiting']) == (0, 1)
    assert box.world.scalar(select(TrackerAlert.mail_attempts)) == 0  # Not a failed try.
    assert box.world.call('POST', '/email', 1).status_code == 503
    checker = Checker(box.world.databases.application, box.world.http, WITH_MAIL, site=SITE)
    mail.send(checker._scope, box.world.http, WITH_MAIL, 'a@example.com', 'Password', ['Words'])
    assert [m['subject'] for m in box.post.mails] == ['Password']
    assert limits.ALERT_MAILS_PER_DAY_ALL < limits.MAILS_PER_DAY_ALL
    monkeypatch.setattr(limits, 'ALERT_MAILS_PER_DAY_ALL', 100)
    monkeypatch.setattr(limits, 'ALERT_MAILS_PER_DAY', 0)
    assert box.run()['emails_waiting'] == 1
    monkeypatch.setattr(limits, 'ALERT_MAILS_PER_DAY', 10)
    assert box.run()['emails_sent'] == 1


def test_the_link_can_be_asked_for_a_few_times_a_day(box):
    answers = [box.world.call('POST', '/email').status_code for _ in range(limits.ADDRESS_CHECKS_PER_DAY + 1)]
    assert answers == [200] * limits.ADDRESS_CHECKS_PER_DAY + [429]


def test_a_site_without_email_says_so(box):
    box.world.client.app.state.tracker_keys = KEYS
    assert box.world.call('GET', '/products').json()['email_ready'] is False
    assert box.world.call('POST', '/email').status_code == 503


def test_words_from_amazon_cannot_become_part_of_the_page(box):
    box.world.add(target='1000'); box.turn_on()
    box.world.run()
    item = TrackerItem(asin=ASIN, name='<img src=x onerror=1>\r\nBcc: a@b.c', image_url='https://evil.example/a.jpg')
    subject, content = emails.alert(f'Back in stock\nx\nPrice: ₹150,000.00\nhttps://www.amazon.in/dp/{ASIN}', None, item, None, '<b>Shop</b>', SITE, 'code')
    assert '\n' not in subject and '\r' not in subject and '₹1,50,000' in subject
    assert '<img' not in content and '<b>Shop' not in content and 'evil.example' not in content
