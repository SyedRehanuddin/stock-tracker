"""Exact-owned fictional graph for Day 19 HTTP and bounded measurement tests."""
from dataclasses import dataclass, field
import secrets
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, select, text

from backend.app.auth.models import AuthRateLimit, AuthSession, PasswordCredential
from backend.app.auth.service import login_keys, rate_key
from backend.app.database import migrations
from backend.app.database.models import (User, UserSettings, UserSubscription, Product,
    StockCheckAttempt, StockEvent, NotificationOutbox, EmailTestAttempt,
    NotificationDeliveryAttempt, TelegramBinding, TelegramLinkChallenge)
from backend.tests.integration.test_auth_http import request


@dataclass(repr=False)
class AuditGraph:
    databases: object
    emails: list
    password: str = field(repr=False)
    owners: list = field(default_factory=list)
    tokens: list = field(default_factory=list, repr=False)
    products: set = field(default_factory=set)

    def register(self, base, count=3):
        for email in self.emails[:count]:
            status, account, _ = request(base, '/api/auth/register', method='POST',
                payload={'email': email, 'password': self.password})
            assert status == 201, f'Fictional registration returned HTTP {status}.'
            assert account['role'] == 'MEMBER'
            self.owners.append(UUID(account['id']))
            status, issued, _ = request(base, '/api/auth/login', method='POST',
                payload={'email': email, 'password': self.password})
            assert status == 200
            self.tokens.append(issued['access_token'])

    def call(self, base, path, who=0, **kwargs):
        return request(base, path, token=self.tokens[who], **kwargs)

    def remember_products(self):
        with self.databases.application.connect() as connection:
            self.products.update(connection.scalars(select(UserSubscription.product_id)
                .where(UserSubscription.user_id.in_(self.owners))))

    def cleanup(self):
        with self.databases.application.begin() as connection:
            migrations.assert_identity(connection, self.databases.app_target)
            # Includes an identity committed before a response/registration assertion failed.
            owners = list(connection.scalars(select(User.id).where(User.email.in_(self.emails))))
            owners = list(set(owners) | set(self.owners))
            self.products.update(connection.scalars(select(UserSubscription.product_id)
                .where(UserSubscription.user_id.in_(owners))))
            assert not connection.scalar(select(UserSubscription.id).where(
                UserSubscription.product_id.in_(self.products), UserSubscription.user_id.not_in(owners)).limit(1)), \
                'Unexpected foreign subscription; do not erase shared history.'
            jobs = select(NotificationOutbox.id).where(NotificationOutbox.recipient_id.in_(owners))
            for model in (NotificationDeliveryAttempt, EmailTestAttempt):
                connection.execute(delete(model).where(model.outbox_id.in_(jobs)))
            connection.execute(delete(NotificationOutbox).where(NotificationOutbox.recipient_id.in_(owners)))
            connection.execute(delete(StockEvent).where(StockEvent.product_id.in_(self.products)))
            connection.execute(delete(StockCheckAttempt).where(StockCheckAttempt.product_id.in_(self.products)))
            for model in (UserSubscription, AuthSession, PasswordCredential, UserSettings,
                          TelegramLinkChallenge, TelegramBinding):
                connection.execute(delete(model).where(model.user_id.in_(owners)))
            connection.execute(delete(User).where(User.id.in_(owners)))
            keys = [rate_key(action, scope, value) for action in ('register', 'login')
                for scope, value in [('peer', '127.0.0.1'), *[('account', email) for email in self.emails]]]
            keys += [rate_key('reauth', 'peer', '127.0.0.1')]
            keys += [login_keys(email, '127.0.0.1')[1] for email in self.emails]
            keys += [rate_key('reauth', 'account', str(owner)) for owner in owners]
            connection.execute(delete(AuthRateLimit).where(AuthRateLimit.key_digest.in_(keys)))
            connection.execute(delete(Product).where(Product.id.in_(self.products)))


@pytest.fixture
def audit_graph(databases):
    suffix = uuid4().hex
    graph = AuditGraph(databases, [f'fictional-day19-{suffix}-{i}@example.com' for i in range(3)],
                       secrets.token_urlsafe(24))
    with databases.application.connect() as connection:
        migrations.assert_identity(connection, databases.app_target)
        # These tests exclusively own this initially empty isolated graph. Never
        # erase a pre-existing peer bucket or compensate for someone else's fixture.
        assert all(connection.scalar(text('SELECT count(*) FROM stocktracker.' + table)) == 0
                   for table in sorted(migrations.TABLES)), 'Test target must be clean before Day 19 fixture.'
    try:
        yield graph
    finally:
        graph.cleanup()
        with databases.application.connect() as connection:
            assert all(connection.scalar(text('SELECT count(*) FROM stocktracker.' + table)) == 0
                       for table in sorted(migrations.TABLES)), 'Day 19 exact-owned cleanup left records.'
