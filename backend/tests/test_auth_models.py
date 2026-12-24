"""Authentication DDL and revision preflight contracts."""
import pytest
from sqlalchemy import CheckConstraint
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable


def test_credentials_are_separate_and_one_per_user():
    from backend.app.auth.models import PasswordCredential
    table=PasswordCredential.__table__
    assert list(table.primary_key.columns.keys())==['user_id']
    assert table.c.password_hash.type.length==512
    assert all(fk.ondelete=='RESTRICT' for fk in table.foreign_key_constraints)
    assert '$argon2id$' in str(CreateTable(table).compile(dialect=postgresql.dialect()))


def test_sessions_have_unique_digest_utc_and_lifecycle_constraints():
    from backend.app.auth.models import AuthSession
    table=AuthSession.__table__
    assert set(table.c.keys())=={'id','user_id','token_digest','created_at','expires_at','revoked_at'}
    assert table.c.token_digest.unique
    assert table.c.expires_at.type.impl.timezone
    checks=' '.join(str(c.sqltext) for c in table.constraints if isinstance(c,CheckConstraint))
    assert 'expires_at > created_at' in checks and 'revoked_at >= created_at' in checks
    assert len(table.indexes)==2


def test_rate_limit_keys_and_counts_are_constrained():
    from backend.app.auth.models import AuthRateLimit
    table=AuthRateLimit.__table__
    assert list(table.primary_key.columns.keys())==['key_digest']
    assert 'attempts > 0' in str(CreateTable(table).compile(dialect=postgresql.dialect()))


def test_known_revision_metadata_is_exact_and_initial_tables_stay_separate():
    from backend.app.database import migrations as m
    old=m.metadata_for_revision('20261017_0001')
    new=m.metadata_for_revision('20261017_0002')
    assert len(old.tables)==6 and len(new.tables)==9
    assert set(old.tables) < set(new.tables)
    with pytest.raises(m.MigrationSafetyError):m.metadata_for_revision('unexpected')


def test_old_revision_preflight_requires_old_schema_verification(monkeypatch):
    from backend.app.database import migrations as m
    monkeypatch.setattr(m,'assert_permissions',lambda *a:None)
    class Context:
        def get_current_heads(self):return ('20261017_0001',)
    class Connection:
        def scalar(self,*a):return True
    monkeypatch.setattr(m,'migration_context',lambda *a:Context())
    checked=[]
    monkeypatch.setattr(m,'verify_schema',lambda connection,**kw:checked.append(kw['revision']))
    target=m.load_target('dev','migration',environ={'MIGRATION_DATABASE_URL':
        'postgresql+psycopg://stocktracker_migrator:FICTIONAL@127.0.0.1/stocktracker_v2'})
    m.prepare_migration(Connection(),target)
    assert checked==['20261017_0001']


def test_revision_snapshot_preserves_every_original_constraint_name():
    from backend.app.database import migrations as m
    for table in m.metadata_for_revision('20261017_0001').tables.values():
        original=m.Base.metadata.tables[table.fullname]
        expected={str(c.name) for c in original.constraints}
        if table.name=='users':
            assert 'ck_users_real_check_turn' in expected
            expected-={'ck_users_scheduler_turn','ck_users_email_verification','ck_users_email_consent','ck_users_real_check_turn'}
        if table.name=='products':expected-={'ck_products_scheduler_retry','uq_products_tracking_reference'}
        if table.name=='user_subscriptions':expected-={'ck_user_subscriptions_label','uq_user_subscriptions_recipient_reference'}
        if table.name=='user_settings':expected-={'ck_user_settings_tracking_delivery_revision'}
        if table.name=='stock_check_attempts':expected-={'ck_stock_check_attempts_mock_sequence','ck_stock_check_attempts_price','uq_stock_check_attempts_event_reference','uq_stock_check_attempts_real_job','fk_stock_check_attempts_real_job_stream','ck_stock_check_attempts_real_job','uq_stock_check_attempts_alert_reference'}
        if table.name=='stock_check_attempts':expected-={'fk_stock_check_attempts_stream_context','ck_stock_check_attempts_tracking_shape','ck_stock_check_attempts_pin_evidence','ck_stock_check_attempts_tracking_name','ck_stock_check_attempts_tracking_currency','ck_stock_check_attempts_reference_price','ck_stock_check_attempts_tracking_image','ck_stock_check_attempts_rating','ck_stock_check_attempts_ratings_count','ck_stock_check_attempts_tracking_metadata'}
        if table.name=='notification_outbox':expected-={'uq_notification_outbox_event_recipient_channel','fk_notification_outbox_event_product','fk_notification_outbox_recipient_subscription','fk_notification_outbox_recipient_id_users','ck_notification_outbox_purpose','ck_notification_outbox_source_subscription','ck_notification_outbox_detached_canceled','uq_notification_outbox_attempt_reference','fk_notification_outbox_telegram_owner'}
        if table.name=='notification_outbox':expected-={'uq_notification_outbox_claim_digest','ck_notification_outbox_lease_generation','ck_notification_outbox_lease_shape','ck_notification_outbox_terminal_reason','ck_notification_outbox_delivery_attempt_limit'}
        if table.name=='notification_outbox':expected-={'uq_notification_outbox_tracking_channel','fk_notification_outbox_tracking_decision'}
        assert {str(c.name) for c in table.constraints}==expected
