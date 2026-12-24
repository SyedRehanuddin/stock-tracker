"""Forgotten passwords on the separate test database, with made-up Brevo and Telegram."""
from concurrent.futures import ThreadPoolExecutor
import json
import re
import time
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
import httpx2
import pytest
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from backend.app.auth import forgotten
from backend.app.auth.models import AuthRateLimit, AuthSession, PasswordCredential
from backend.app.browser.config import BrowserSettings
from backend.app.database.models import AccountStatus, User
from backend.app.main import create_app
from backend.app.tracker import limits
from backend.app.tracker.models import TrackerTelegram, TrackerUsage

pytestmark = pytest.mark.db_integration
ORIGIN, OLD, NEW = 'https://localhost:5173', 'Fictional old password 42!', 'Fictional new password 43!'
KEYS = {'TELEGRAM_BOT_TOKEN': 't', 'BREVO_API_KEY': 'b', 'MAIL_FROM': 'site@example.com'}


class Site:
    def __init__(self, databases):
        self.engine, self.mails, self.chats, self.works, self.peer = databases.application, [], [], True, str(uuid4())
        self.app = create_app(database_settings=databases.app_target.settings, browser_settings=BrowserSettings(ORIGIN, b'k' * 40))
        self.app.state.tracker_keys, self.app.state.later = dict(KEYS), lambda work, *details: work(*details)
        self.app.state.tracker_client = httpx2.Client(transport=httpx2.MockTransport(self.internet))
        self.email = f'fictional-forgot-{uuid4().hex}@example.com'
        assert self.post('register', email=self.email, password=OLD).status_code == 201
        with Session(self.engine) as session:
            self.user = session.scalar(select(User.id).where(User.email == self.email))

    def internet(self, request):
        body = json.loads(request.content)
        if not self.works:
            return httpx2.Response(500, json={})
        if request.url.host == 'api.brevo.com':
            assert request.headers['api-key'] == 'b' and body['sender']['email'] == 'site@example.com'
            self.mails.append(body)
            return httpx2.Response(201, json={'messageId': '<1>'})
        assert request.url.host == 'api.telegram.org' and body['link_preview_options'] == {'is_disabled': True}
        self.chats.append(body)
        return httpx2.Response(200, json={'ok': True, 'result': {}})

    def visitor(self):
        return TestClient(self.app, base_url=ORIGIN, client=(self.peer, 1))

    def post(self, path, client=None, **body):
        client = client or self.visitor()
        proof = client.get('/api/browser/auth/csrf', headers={'Origin': ORIGIN, 'X-StockTracker-CSRF': 'bootstrap'})
        return client.post('/api/browser/auth/' + path, json=body,
                           headers={'Origin': ORIGIN, 'X-CSRF-Token': proof.json()['csrf_token']})

    def forgot(self, email=None):
        return self.post('password/forgot', email=email or self.email)

    def code(self):
        assert self.forgot().status_code == 202
        return re.search(re.escape(ORIGIN) + r'/#/reset/([A-Za-z0-9_-]+)"', self.mails[-1]['htmlContent'])[1]

    def reset(self, code, password=NEW):
        return self.post('password/reset', code=code, new_password=password)

    def login(self, password, client=None):
        return self.post('login', client, email=self.email, password=password).status_code

    def change(self, statement):
        with self.engine.begin() as connection:
            connection.execute(statement)


@pytest.fixture
def site(databases):
    with databases.application.begin() as c:
        before = set(c.scalars(select(AuthRateLimit.key_digest)))
        c.execute(delete(TrackerUsage).where(TrackerUsage.name.like('mail:%')))
    site = Site(databases)
    try:
        yield site
    finally:
        site.app.state.tracker_client.close()
        with databases.application.begin() as c:
            for table in (TrackerTelegram, AuthSession, PasswordCredential):
                c.execute(delete(table).where(table.user_id == site.user))
            c.execute(delete(User).where(User.id == site.user))
            c.execute(delete(TrackerUsage).where(TrackerUsage.name.like('mail:%') | TrackerUsage.name.like('password-link:%')))
            c.execute(delete(AuthRateLimit).where(AuthRateLimit.key_digest.not_in(before)))


def test_a_link_sets_a_new_password_once_and_signs_out_every_browser(site):
    browser = site.visitor()
    assert site.login(OLD, browser) == 200
    first, code = site.code(), site.code()
    assert site.reset(code).status_code == 204
    assert browser.get('/api/auth/me', headers={'Origin': ORIGIN}).status_code == 401
    assert site.mails[-1]['subject'] == 'Your Stock Tracker password was changed'
    assert site.login(OLD) == 401 and site.login(NEW) == 200
    for used in (code, first):  # Also the other link that was sent before the change.
        answer = site.reset(used, OLD)
        assert answer.status_code == 400 and 'already used' in answer.json()['detail']
    assert site.login(NEW) == 200


def test_the_answer_is_the_same_for_an_unknown_and_a_closed_account(site):
    known = site.forgot()
    sent = len(site.mails)
    unknown = site.forgot(f'nobody-{uuid4().hex}@example.com')
    site.change(update(User).where(User.id == site.user).values(status=AccountStatus.DISABLED))
    closed = site.forgot()
    assert known.status_code == unknown.status_code == closed.status_code == 202
    assert known.json() == unknown.json() == closed.json() == {'email': True, 'telegram': True, 'minutes': 30}
    assert sent == len(site.mails) == 1


def test_the_account_is_looked_up_only_after_the_answer(site):
    waiting = []
    site.app.state.later = lambda *job: waiting.append(job)
    assert site.forgot().status_code == 202 and not site.mails and len(waiting) == 1


def test_the_real_background_sender_delivers(site):
    del site.app.state.later
    assert site.forgot().status_code == 202
    for _ in range(200):
        if site.mails:
            break
        time.sleep(.05)
    assert len(site.mails) == 1


def test_telegram_gets_the_link_too_and_is_enough_without_email(site):
    site.change(TrackerTelegram.__table__.insert().values(user_id=site.user, chat_id=77))
    code = site.code()
    assert site.chats[0]['chat_id'] == 77 and code in site.chats[0]['text']
    del site.app.state.tracker_keys['BREVO_API_KEY']
    assert site.forgot().json()['email'] is False
    assert len(site.chats) == 2 and len(site.mails) == 1
    del site.app.state.tracker_keys['TELEGRAM_BOT_TOKEN']
    assert site.forgot().status_code == 503


def test_expired_changed_and_borrowed_links_do_not_work(site):
    code, now = site.code(), time.time()
    changed = code[:40] + ('A' if code[40] != 'A' else 'B') + code[41:]
    for wrong in (changed, code[:-4], 'x', '', code + 'é', 'A' * 75):
        assert site.reset(wrong).status_code == 400
    with Session(site.engine) as session:
        stored = session.get(PasswordCredential, site.user).password_hash
    assert site.reset(forgotten.make_code(b'other' * 8, site.user, stored)).status_code == 400
    old = forgotten.make_code(b'k' * 40, site.user, stored, now=now - 31 * 60)
    assert site.reset(old).status_code == 400
    assert site.login(OLD) == 200
    assert site.reset(forgotten.make_code(b'k' * 40, site.user, stored, now=now - 29 * 60)).status_code == 204


def test_a_weak_password_is_refused_and_the_link_still_works(site):
    code = site.code()
    assert site.reset(code, 'too short').status_code == 422
    assert site.reset(code).status_code == 204


def test_two_uses_at_once_only_one_wins(site):
    code = site.code()
    with ThreadPoolExecutor(2) as pool:
        answers = [job.result().status_code for job in [pool.submit(site.reset, code, NEW + str(n)) for n in range(2)]]
    assert sorted(answers) == [204, 400]


def test_asking_is_limited_per_address_and_per_day(site):
    assert [site.forgot().status_code for _ in range(4)] == [202, 202, 202, 429]
    assert len(site.mails) == 3
    site.change(update(TrackerUsage).where(TrackerUsage.name.like(f'password-link:{site.user}:%')).values(used=limits.PASSWORD_LINKS_PER_DAY))
    site.change(delete(AuthRateLimit).where(AuthRateLimit.window_started_at > func.now() - func.make_interval(0, 0, 0, 0, 1)))
    assert site.forgot().status_code == 202 and len(site.mails) == 3
    site.change(delete(TrackerUsage).where(TrackerUsage.name.like('password-link:%')))
    site.change(update(TrackerUsage).where(TrackerUsage.name.like('mail:%')).values(used=limits.MAILS_PER_DAY_ALL))
    assert site.forgot().status_code == 202 and len(site.mails) == 3


def test_a_person_locked_out_by_wrong_guesses_can_sign_in_after_the_reset(site):
    assert [site.login('wrong') for _ in range(6)][-1] == 429
    assert site.reset(site.code()).status_code == 204
    assert site.login(NEW) == 200


def test_a_failed_message_is_logged_without_the_person(site, capsys):
    site.change(TrackerTelegram.__table__.insert().values(user_id=site.user, chat_id=77))
    site.works = False
    assert site.forgot().status_code == 202
    printed = capsys.readouterr().out
    assert 'Brevo' in printed and 'Telegram' in printed and site.email not in printed and '77' not in printed


def test_other_sites_cannot_ask(site):
    assert site.visitor().post('/api/browser/auth/password/forgot', json={'email': site.email},
                               headers={'Origin': 'https://evil.example'}).status_code == 403
    assert isinstance(site.user, UUID) and not site.mails
