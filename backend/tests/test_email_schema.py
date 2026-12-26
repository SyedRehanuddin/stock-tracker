"""Current email foundation and frozen earlier schema/migration contracts."""
from io import StringIO
from alembic import command


def test_revision_eight_adds_safe_contact_evidence_and_test_only_attempt_ledger():
    from backend.app.database import migrations as m
    from backend.app.database.models import User, NotificationOutbox, EmailTestAttempt
    assert m.REVISION=='20261226_0037'
    for name in ('email_verified_at','email_verified_digest','email_consented_at','email_authorization_id'):
        assert User.__table__.c[name].nullable and User.__table__.c[name].server_default is None
    assert 'TEST_ACCEPTED' in NotificationOutbox.__table__.c.state.type.enums
    assert {'email_authorization_id','email_identity_digest','email_verified_at','email_consented_at'} <= set(NotificationOutbox.__table__.c.keys())
    assert EmailTestAttempt.__tablename__=='email_test_attempts'
    for suffix in range(1,8):
        old=m.metadata_for_revision(f'20261017_{suffix:04}')
        assert 'email_verified_at' not in old.tables['stocktracker.users'].c
        assert 'email_authorization_id' not in old.tables['stocktracker.notification_outbox'].c
        assert 'stocktracker.email_test_attempts' not in old.tables
    buffer=StringIO();command.upgrade(m.alembic_config(output_buffer=buffer),'20261017_0007:20261017_0008',sql=True)
    sql=buffer.getvalue()
    assert 'CREATE TABLE stocktracker.email_test_attempts' in sql
    assert 'TEST_ACCEPTED' in sql and 'POSTCOMPILE' not in sql
    assert 'REVOKE UPDATE' in sql and 'TRUNCATE' not in sql
