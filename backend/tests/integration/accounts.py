"""Two made-up people who are signed in, for the tests of accounts and sign-ins."""
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from time import monotonic, sleep
from uuid import uuid4
import secrets

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import delete, text

from backend.app.auth.models import AuthRateLimit, AuthSession, PasswordCredential
from backend.app.auth.security import hash_password, token_digest
from backend.app.auth.service import login_keys, rate_key
from backend.app.database import migrations as m
from backend.app.database.models import User
from backend.app.main import create_app

PASSWORD = 'Fictional account password 42!'
NEW_PASSWORD = 'A different fictional password 73!'


@dataclass(repr=False)
class Accounts:
    clients: list
    users: list
    tokens: list = field(repr=False)
    app: object
    databases: object

    def email(self, who=0):
        return f'fictional-account-{self.users[who].hex}@example.com'

    def call(self, method, path, who=0, **options):
        return self.clients[who].request(method, path, headers={'Authorization': 'Bearer ' + self.tokens[who]}, **options)

    def sign_in(self, password=PASSWORD):
        return self.clients[0].post('/api/auth/login', json={'email': self.email(), 'password': password})

    def sensitive(self, action, **body):
        return self.call('post', '/api/auth/' + action, json={'current_password': PASSWORD} | body)


def insert(connection, user, token, **more):
    now = datetime.now(UTC)
    connection.execute(User.__table__.insert().values(id=user, email=f'fictional-account-{user.hex}@example.com', **more))
    connection.execute(PasswordCredential.__table__.insert().values(user_id=user, password_hash=hash_password(PASSWORD)))
    connection.execute(AuthSession.__table__.insert().values(id=uuid4(), user_id=user, token_digest=token_digest(token),
                                                             created_at=now, expires_at=now + timedelta(hours=1)))


@pytest.fixture
def account(databases):
    app = create_app(database_settings=databases.app_target.settings)
    users, tokens = [uuid4(), uuid4()], [secrets.token_urlsafe(32), secrets.token_urlsafe(32)]
    with databases.application.begin() as c:
        m.assert_identity(c, databases.app_target)
        for user, token in zip(users, tokens):
            insert(c, user, token)
    with TestClient(app) as first, TestClient(app) as second:
        w = Accounts([first, second], users, tokens, app, databases)
        try:
            yield w
        finally:
            peers = ('testclient', '127.0.0.1')
            emails = [w.email(who) for who in range(len(users))]
            keys = [rate_key('reauth', 'account', str(user)) for user in users]
            keys += [rate_key('login', 'account', email) for email in emails]
            keys += [login_keys(email, peer)[1] for email in emails for peer in peers]
            keys += [rate_key(action, 'peer', peer) for action in ('login', 'reauth') for peer in peers]
            with databases.application.begin() as c:
                m.assert_identity(c, databases.app_target)
                for table in (AuthSession, PasswordCredential):
                    c.execute(delete(table).where(table.user_id.in_(users)))
                c.execute(delete(User).where(User.id.in_(users)))
                c.execute(delete(AuthRateLimit).where(AuthRateLimit.key_digest.in_(keys)))


def wait_for_lock(w, pid, *, timeout=5):
    """Until PostgreSQL itself says that this connection waits for somebody else's row."""
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        with w.databases.application.connect() as c:
            if c.scalar(text("SELECT EXISTS(SELECT 1 FROM pg_locks WHERE pid=:pid AND NOT granted AND locktype='transactionid')"), {'pid': pid}):
                return
        sleep(.01)
    raise AssertionError('Competing backend did not wait on a PostgreSQL lock.')
