"""Offline token and fictional-email invariants, without sockets or credentials."""
import secrets
import pytest
from pydantic import ValidationError
from backend.app.auth.recovery import challenge_digest, FictionalRecoverySink, RecoveryMessage
from backend.app.auth.recovery_schemas import RecoveryRequest, ResetInput, VerificationInput
from backend.app.email_delivery.transport import TransportOutcome


def test_tokens_are_purpose_separated_and_raw_values_are_not_represented():
    value = secrets.token_urlsafe(32)
    assert len(value) == 43
    assert challenge_digest('VERIFY_EMAIL', value) != challenge_digest('RESET_PASSWORD', value)
    assert len(challenge_digest('VERIFY_EMAIL', value)) == 64
    message = RecoveryMessage('fictional-owner@example.com', 'VERIFY_EMAIL', value)
    assert value not in repr(message)
    sink = FictionalRecoverySink()
    assert sink.submit(message).outcome == TransportOutcome.ACCEPTED
    assert value not in repr(sink)
    assert sink.messages[0].token == value


@pytest.mark.parametrize('token', ['', 'x'*42, 'x'*44, 'a/b'+'x'*40, 'x'*42+'\n'])
def test_token_inputs_are_exact_bounded_secrets(token):
    with pytest.raises(ValidationError): VerificationInput(token=token)


def test_reset_reuses_existing_password_and_email_validation_without_echoing_secrets():
    token = secrets.token_urlsafe(32)
    data = ResetInput(email=' OWNER@EXAMPLE.COM ', token=token, new_password='a secure fictional password')
    assert data.email == 'owner@example.com'
    assert token not in repr(data)
    assert 'a secure fictional password' not in repr(data)
    for password in ['short', '\n'+'a'*20, ' '*20]:
        with pytest.raises(ValidationError): ResetInput(email='owner@example.com', token=token, new_password=password)
    with pytest.raises(ValidationError): RecoveryRequest(email='invalid')
    with pytest.raises(ValidationError): VerificationInput(token=token, owner='someone')


@pytest.mark.parametrize('recipient', ['real@gmail.com', 'fictional@example.com\r\nBcc: x@example.com'])
def test_fictional_transport_refuses_real_or_unsafe_recipients(recipient):
    with pytest.raises(ValueError): RecoveryMessage(recipient, 'RESET_PASSWORD', secrets.token_urlsafe(32))


def test_fictional_transport_is_bounded_and_reports_no_external_delivery():
    sink = FictionalRecoverySink(capacity=2, outcomes=(TransportOutcome.AMBIGUOUS,))
    for _ in range(3):
        result = sink.submit(RecoveryMessage('fictional-owner@example.com', 'RESET_PASSWORD', secrets.token_urlsafe(32)))
        assert not result.externally_delivered
        assert result.outcome == TransportOutcome.AMBIGUOUS
    assert len(sink.messages) == 2


def test_disabled_request_has_no_account_lookup_or_credential_access(monkeypatch):
    from backend.app.auth.recovery import RecoveryService
    from types import SimpleNamespace
    monkeypatch.setenv('RECOVERY_ENABLED', '1')
    service = RecoveryService(SimpleNamespace())
    known = service.request_reset('fictional@example.com', 'test')
    missing = service.request_reset('fictional-missing@example.com', 'test')
    assert known == missing and not known.delivery_enabled


@pytest.mark.parametrize('lifetime', [0, 59, 901, True, 60.5])
def test_proof_lifetime_cannot_be_disabled_or_unbounded(lifetime):
    from backend.app.auth.recovery import RecoveryService
    with pytest.raises(ValueError): RecoveryService(None, lifetime_seconds=lifetime)


def test_fictional_injection_is_refused_before_development_connection():
    from backend.app.main import create_app
    from backend.app.database.config import DatabaseSettings
    from sqlalchemy.engine import URL
    settings = DatabaseSettings(URL.create('postgresql+psycopg', username='stocktracker_app', password='SYNTHETIC_ONLY', host='localhost', database='stocktracker_v2'))
    with pytest.raises(ValueError, match='guarded test'):
        create_app(database_settings=settings, recovery_transport=FictionalRecoverySink())


def test_additive_migration_and_all_previous_tables_are_preserved():
    from backend.app.database import migrations as m
    from alembic import command
    from io import StringIO
    old, new = m.metadata_for_revision('20261028_0024'), m.metadata_for_revision(m.REVISION)
    assert len(old.tables) == 25 and sum(len(t.constraints) for t in old.tables.values()) == 247
    assert len(new.tables) ==37 and sum(len(t.constraints) for t in new.tables.values()) == 287
    for name, table in old.tables.items():
        assert list(table.c.keys()) == list(new.tables[name].c.keys())
        assert {str(c.name) for c in table.constraints} == {str(c.name) for c in new.tables[name].constraints}
    out = StringIO()
    command.upgrade(m.alembic_config(output_buffer=out), '20261028_0024:20261029_0025', sql=True)
    sql = out.getvalue()
    assert sql.count('CREATE TABLE ') == 2
    assert 'DROP ' not in sql and 'UPDATE stocktracker.users' not in sql and 'ALTER TABLE stocktracker.users' not in sql
