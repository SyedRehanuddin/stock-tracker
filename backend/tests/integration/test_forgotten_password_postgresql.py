"""Forgotten passwords on the separate test database, with made-up Brevo and Telegram."""
import base64
from concurrent.futures import ThreadPoolExecutor
import json
import re
import time
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
import httpx2
import pytest
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.orm import Session

from backend.app.auth import forgotten
from backend.app.auth.models import AuthRateLimit, AuthSession, PasswordCredential
from backend.app.browser.config import BrowserSettings
from backend.app.database.models import AccountStatus, User
from backend.app.main import create_app
from backend.app.tracker import limits
from backend.app.tracker.models import TrackerEmail, TrackerTelegram, TrackerUsage

pytestmark = pytest.mark.db_integration
ORIGIN, OLD, NEW = 'https://localhost:5173', 'Fictional old password 42!', 'Fictional new password 43!'
COUNTERS = or_(*[TrackerUsage.name.like(name) for name in ('mail:%', 'password-%', 'accounts:%')])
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
        return TestClient(self.app, base_url=ORIGIN, client=self.peer and (self.peer, 1))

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

    def chat_code(self):
        assert self.forgot().status_code == 202
        return re.search(re.escape(ORIGIN) + r'/#/reset/([A-Za-z0-9_-]+)', str(self.chats[-1]['reply_markup']))[1]

    def connect(self, chat=77):
        self.change(TrackerTelegram.__table__.insert().values(user_id=self.user, chat_id=chat))

    def confirm(self):
        self.change(TrackerEmail.__table__.insert().values(user_id=self.user, confirmed_at=func.now()))

    def chat(self):
        with Session(self.engine) as session:
            row = session.get(TrackerTelegram, self.user)
            return row and row.chat_id

    def soon(self):
        """The next 15 minutes: only the daily limits still hold."""
        self.change(delete(AuthRateLimit).where(AuthRateLimit.window_started_at > func.now() - func.make_interval(0, 0, 0, 0, 1)))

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
        c.execute(delete(TrackerUsage).where(COUNTERS))
    site = Site(databases)
    try:
        yield site
    finally:
        site.app.state.tracker_client.close()
        with databases.application.begin() as c:
            for table in (TrackerTelegram, TrackerEmail, AuthSession, PasswordCredential):
                c.execute(delete(table).where(table.user_id == site.user))
            c.execute(delete(User).where(User.id == site.user))
            c.execute(delete(TrackerUsage).where(COUNTERS))
            c.execute(delete(AuthRateLimit).where(AuthRateLimit.key_digest.not_in(before)))


def test_a_link_sets_a_new_password_once_and_signs_out_every_browser(site):
    browser = site.visitor()
    assert site.login(OLD, browser) == 200
    first, code = site.code(), site.code()
    changed = site.reset(code)
    assert changed.status_code == 200 and changed.json() == {'telegram_disconnected': False}
    assert browser.get('/api/auth/me', headers={'Origin': ORIGIN}).status_code == 401
    assert site.mails[-1]['subject'] == 'Your BuyYet password was changed'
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
    assert known.json() == unknown.json() == closed.json() == {'email': True, 'telegram': True, 'minutes': 30, 'crowded': False}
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
    site.connect()
    code = site.code()
    assert site.chats[0]['chat_id'] == 77 and '/#/reset/' in str(site.chats[0]['reply_markup']) and code not in str(site.chats[0])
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
    assert site.reset(forgotten.make_code(b'other' * 8, site.user, forgotten.EMAIL, '0')).status_code == 400
    old = forgotten.make_code(b'k' * 40, site.user, forgotten.EMAIL, '0', now=now - 31 * 60)
    assert site.reset(old).status_code == 400
    assert site.login(OLD) == 200
    site.soon()
    assert site.reset(forgotten.make_code(b'k' * 40, site.user, forgotten.EMAIL, '0', now=now - 29 * 60)).status_code == 200


def test_a_weak_password_is_refused_and_the_link_still_works(site):
    code = site.code()
    assert site.reset(code, 'too short').status_code == 422
    assert site.reset(code).status_code == 200


def test_two_uses_at_once_only_one_wins(site):
    code = site.code()
    with ThreadPoolExecutor(2) as pool:
        answers = [job.result().status_code for job in [pool.submit(site.reset, code, NEW + str(n)) for n in range(2)]]
    assert sorted(answers) == [200, 400]


def test_asking_is_limited_per_address_and_per_day(site):
    assert [site.forgot().status_code for _ in range(4)] == [202, 202, 202, 429]
    assert len(site.mails) == 3
    site.change(update(TrackerUsage).where(TrackerUsage.name.like('password-link:%')).values(used=limits.PASSWORD_LINKS_PER_DAY))
    site.soon()
    assert site.forgot().status_code == 202 and len(site.mails) == 3
    site.change(delete(TrackerUsage).where(TrackerUsage.name.like('password-link:%')))
    site.change(update(TrackerUsage).where(TrackerUsage.name.like('mail:%')).values(used=limits.MAILS_PER_DAY_ALL))
    assert site.forgot().status_code == 202 and len(site.mails) == 3


def test_a_person_locked_out_by_wrong_guesses_can_sign_in_after_the_reset(site):
    assert [site.login('wrong') for _ in range(6)][-1] == 429
    assert site.reset(site.code()).status_code == 200
    assert site.login(NEW) == 200


def test_a_link_by_email_disconnects_a_chat_that_somebody_else_connected(site):
    site.connect()
    assert site.reset(site.code()).json() == {'telegram_disconnected': True}
    assert site.chat() is None
    assert 'Telegram was disconnected too' in site.mails[-1]['htmlContent'] and f'href="{ORIGIN}/#/forgot"' in site.mails[-1]['htmlContent']
    sent = len(site.chats)
    assert site.forgot().status_code == 202 and len(site.chats) == sent  # Later links do not go there.


def test_an_unfinished_invitation_ends_with_every_reset(site):
    invited = TrackerTelegram.__table__.insert().values(user_id=site.user, code_digest='a' * 64, code_expires_at=func.now() + func.make_interval(0, 0, 0, 0, 1))
    site.change(invited)
    assert site.reset(site.code()).json() == {'telegram_disconnected': False}  # Nothing was connected, so nothing is said.
    with Session(site.engine) as session:
        assert session.get(TrackerTelegram, site.user) is None
    site.change(delete(TrackerEmail).where(TrackerEmail.user_id == site.user))
    site.change(invited)
    site.change(update(TrackerTelegram).where(TrackerTelegram.user_id == site.user).values(chat_id=77))
    assert site.reset(site.chat_code()).status_code == 200
    with Session(site.engine) as session:
        assert session.get(TrackerTelegram, site.user).code_digest is None


def test_a_link_in_telegram_keeps_the_chat_and_the_link_by_email_still_wins(site):
    site.connect()
    code = site.chat_code()
    by_email = re.search(r'/#/reset/([A-Za-z0-9_-]+)"', site.mails[-1]['htmlContent'])[1]
    assert site.reset(code).json() == {'telegram_disconnected': False} and site.chat() == 77
    assert site.reset(code).status_code == 400
    assert site.reset(by_email, OLD).json() == {'telegram_disconnected': True}
    assert site.login(OLD) == 200 and site.chat() is None


def test_a_link_in_telegram_ends_with_its_chat_and_cannot_pass_as_one_by_email(site):
    site.connect()
    code = site.chat_code()
    raw = bytearray(base64.urlsafe_b64decode(code + '=' * (-len(code) % 4)))
    assert raw[24:25] == forgotten.TELEGRAM
    raw[24:25] = forgotten.EMAIL
    assert site.reset(base64.urlsafe_b64encode(raw).decode().rstrip('=')).status_code == 400
    site.change(update(TrackerTelegram).where(TrackerTelegram.user_id == site.user).values(chat_id=78))
    assert site.reset(code).status_code == 400
    site.change(delete(TrackerTelegram).where(TrackerTelegram.user_id == site.user))
    assert site.reset(code).status_code == 400 and site.login(OLD) == 200


def test_with_a_confirmed_address_the_chat_only_hears_about_it(site):
    site.connect(); site.confirm()
    assert site.forgot().status_code == 202
    assert len(site.mails) == 1 and '/#/reset/' not in str(site.chats[-1]) and 'in your email' in site.chats[-1]['text']
    del site.app.state.tracker_keys['BREVO_API_KEY']  # Without any email, Telegram is the only way left.
    assert site.reset(site.chat_code()).status_code == 200


def test_using_a_link_by_email_confirms_the_address_but_turns_no_alerts_on(site):
    assert site.reset(site.code()).status_code == 200
    with Session(site.engine) as session:
        row = session.get(TrackerEmail, site.user)
        assert row.confirmed_at is not None and row.since is None


def test_one_visitor_cannot_use_up_the_emails_and_owners_still_get_theirs(site, monkeypatch):
    monkeypatch.setattr(limits, 'MAILS_ASKED_PER_VISITOR', 2)
    answers = [site.forgot(f'nobody-{uuid4().hex}@example.com').json()['crowded'] for _ in range(3)]
    assert answers == [False, False, True]
    assert site.forgot().json()['crowded'] is True and not site.mails
    site.confirm()
    assert site.forgot().status_code == 202 and len(site.mails) == 1  # A confirmed address always gets its link.
    site.change(delete(TrackerEmail).where(TrackerEmail.user_id == site.user))
    site.peer = str(uuid4())
    assert site.forgot().json()['crowded'] is False and len(site.mails) == 2


def test_visitors_without_an_address_are_never_counted_together(site, monkeypatch):
    monkeypatch.setattr(limits, 'MAILS_ASKED_PER_VISITOR', 1)
    site.peer = None
    assert not any(site.forgot(f'nobody-{uuid4().hex}@example.com').json()['crowded'] for _ in range(20))
    assert site.forgot().status_code == 202 and len(site.mails) == 1


def test_each_kind_of_email_has_its_own_part_of_the_day(site, monkeypatch):
    monkeypatch.setattr(limits, 'UNPROVEN_LINKS_PER_DAY_ALL', 1)
    assert site.forgot().status_code == site.forgot().status_code == 202 and len(site.mails) == 1
    site.confirm()
    assert site.forgot().status_code == 202 and len(site.mails) == 2  # Typed-in addresses cannot use up the owners' part.
    parts = (limits.ALERT_MAILS_PER_DAY_ALL, limits.ADDRESS_CHECKS_PER_DAY_ALL, limits.PASSWORD_LINKS_PER_DAY_ALL, limits.PASSWORD_NOTICES_PER_DAY_ALL)
    assert sum(parts) <= limits.MAILS_PER_DAY_ALL and limits.UNPROVEN_LINKS_PER_DAY < limits.PASSWORD_LINKS_PER_DAY


def test_signing_out_everywhere_disconnects_telegram(site):
    browser = site.visitor()
    assert site.login(OLD, browser) == 200
    site.connect()
    proof = browser.get('/api/browser/auth/csrf', headers={'Origin': ORIGIN, 'X-StockTracker-CSRF': 'bootstrap'}).json()['csrf_token']
    assert browser.post('/api/auth/logout-all', json={'current_password': OLD}, headers={'Origin': ORIGIN, 'X-CSRF-Token': proof}).status_code == 204
    assert site.chat() is None


def test_guesses_from_elsewhere_do_not_lock_the_owner_out(site):
    owner, site.peer = site.peer, str(uuid4())
    assert [site.login('wrong') for _ in range(12)][5:] == [429] * 7
    site.peer = owner
    assert site.login(OLD) == 200
    for _ in range(6):  # Many connections together are still stopped.
        site.peer = str(uuid4())
        [site.login('wrong') for _ in range(5)]
    assert site.login(OLD) == 429


def test_one_connection_cannot_make_accounts_all_day(site, monkeypatch):
    monkeypatch.setattr(limits, 'ACCOUNTS_PER_VISITOR', 1)  # The account of this test was the first one.
    made = f'fictional-forgot-{uuid4().hex}@example.com'
    answer = site.post('register', email=made, password=OLD)
    assert answer.status_code == 429 and 'internet connection' in answer.json()['detail'] and 'retry-after' not in answer.headers
    with Session(site.engine) as session:
        assert session.scalar(select(User.id).where(User.email == made)) is None


def test_a_failed_message_is_logged_without_the_person(site, capsys):
    site.connect()
    site.works = False
    assert site.forgot().status_code == 202
    printed = capsys.readouterr().out
    assert 'Brevo' in printed and 'Telegram' in printed and site.email not in printed and '77' not in printed


def test_other_sites_cannot_ask(site):
    assert site.visitor().post('/api/browser/auth/password/forgot', json={'email': site.email},
                               headers={'Origin': 'https://evil.example'}).status_code == 403
    assert isinstance(site.user, UUID) and not site.mails
