"""Synthetic SMTP sessions only: no DNS, sockets, real sender or credentials."""
from datetime import UTC, datetime, timedelta
from email import policy
from email.parser import BytesParser
from types import SimpleNamespace
from uuid import uuid4
import smtplib
import asyncio
import pytest


def contracts():
    from backend.app.email_delivery.secure_smtp import SMTPConfig, SMTPSecret, SecureSMTP, recovery_mail
    config = SMTPConfig('smtp.example.com', 'sender@example.com')
    secret = SMTPSecret('synthetic-user', 'SYNTHETIC_PASSWORD_ONLY')
    source = SimpleNamespace(resolve=lambda: secret)
    return config, source, SecureSMTP, recovery_mail


class Wire:
    def __init__(self, *, failure=None, refused=None):
        self.failure, self.refused = failure, refused or {}
        self.calls = []; self.message = None; self.closed = False
    async def ehlo(self): self.calls.append('ehlo'); return 250, b'synthetic'
    async def login(self, user, password):
        self.calls.append('login')
        if self.failure == 'auth': raise smtplib.SMTPAuthenticationError(535, b'PRIVATE_RESPONSE')
    async def sendmail(self, sender, recipients, message):
        self.calls.append('send'); self.message = message
        if self.failure == 'timeout': raise TimeoutError('PRIVATE_RESPONSE')
        if self.failure == 'data': raise smtplib.SMTPDataError(451, b'PRIVATE_RESPONSE')
        return self.refused
    def close(self): self.closed = True


def message():
    config, source, cls, render = contracts()
    raw = 's' * 43
    return config, source, cls, render(recipient='owner@example.com', purpose='RESET_PASSWORD',
        token=raw, attempt_id=uuid4(), expires_at=datetime.now(UTC) + timedelta(minutes=5)), raw


def test_public_adapter_is_disabled_before_secret_lookup_or_client_creation(monkeypatch):
    config, source, cls, mail, _ = message()
    def fail(): pytest.fail('Secret or native network was accessed')
    source.resolve = fail
    adapter = cls(config, source)
    monkeypatch.setattr(adapter, '_client', fail)
    with pytest.raises(RuntimeError, match='disabled'): adapter.submit(mail)


def test_single_tls_exchange_formats_manual_proof_and_never_logs_secrets(monkeypatch, caplog):
    config, source, cls, mail, raw = message(); wire = Wire()
    adapter = cls(config, source)
    async def client(): return wire
    monkeypatch.setattr(adapter, '_client', client)
    result = asyncio.run(adapter._submit_once(mail))
    assert result.status == 'ACCEPTED_BY_SERVER' and result.recipient_delivered is False
    assert wire.calls == ['ehlo', 'login', 'send'] and wire.closed
    parsed = BytesParser(policy=policy.default).parsebytes(wire.message)
    assert parsed['To'] == 'owner@example.com' and parsed['From'] == config.sender
    assert raw in parsed.get_content() and 'https://' not in parsed.get_content()
    assert all(x not in repr(mail) + repr(adapter) + repr(source.resolve()) + repr(result) + caplog.text
        for x in [raw, 'SYNTHETIC_PASSWORD_ONLY', 'owner@example.com', 'PRIVATE_RESPONSE'])


@pytest.mark.parametrize('failure,status', [('auth','REJECTED'), ('timeout','UNCERTAIN'), ('data','UNCERTAIN')])
def test_no_retry_and_sanitized_failure(monkeypatch, failure, status):
    config, source, cls, mail, raw = message(); wire = Wire(failure=failure)
    adapter = cls(config, source)
    async def client(): return wire
    monkeypatch.setattr(adapter, '_client', client)
    result = asyncio.run(adapter._submit_once(mail))
    assert result.status == status and wire.calls.count('send') <= 1 and wire.closed
    assert raw not in repr(result) and 'PRIVATE_RESPONSE' not in repr(result)
    # A private wire object cannot execute its same attempt twice, even after uncertainty.
    again = asyncio.run(adapter._submit_once(mail))
    assert again.status == 'BLOCKED' and wire.calls.count('send') <= 1


def test_expired_processing_is_uncertain_and_expired_proof_is_never_sent(monkeypatch):
    config, source, cls, mail, _ = message(); wire = Wire()
    times = iter([0, 1, 2, 31])
    adapter = cls(config, source)
    async def client(): return wire
    monkeypatch.setattr(adapter, '_client', client)
    monkeypatch.setattr('backend.app.email_delivery.secure_smtp.monotonic', lambda: next(times))
    assert asyncio.run(adapter._submit_once(mail)).status == 'UNCERTAIN'
    assert wire.closed and wire.calls.count('send') == 1


@pytest.mark.parametrize('host', ['localhost', '127.0.0.1', 'smtp.example.com/path', 'https://smtp.example.com',
    'smtp.example.com\n', 'smtp.example.com:465', 'smtp.internal', 'user@smtp.example.com'])
def test_config_rejects_unsafe_destinations(host):
    from backend.app.email_delivery.secure_smtp import SMTPConfig
    with pytest.raises(ValueError): SMTPConfig(host, 'sender@example.com')


@pytest.mark.parametrize('change', [{'port':25}, {'timeout_seconds':0}, {'timeout_seconds':61}, {'timeout_seconds':True},
    {'sender':'sender@example.com\r\nBcc: other@example.com'}, {'host':'smtp.example.com.'}])
def test_config_is_bounded_and_tls_only(change):
    from backend.app.email_delivery.secure_smtp import SMTPConfig
    values = dict(host='smtp.example.com', sender='sender@example.com') | change
    with pytest.raises(ValueError): SMTPConfig(**values)


def test_native_constructor_has_no_implicit_provider_or_environment_enablement(monkeypatch):
    from backend.app.email_delivery.secure_smtp import SMTPConfig, SecureSMTP
    monkeypatch.setenv('SMTP_ENABLED', 'true')
    adapter = SecureSMTP(SMTPConfig('smtp.example.com','sender@example.com'), None)
    with pytest.raises(RuntimeError, match='configured'): asyncio.run(adapter._client())


def test_native_adapter_cannot_enter_existing_fake_recovery_or_outbox():
    from backend.app.auth.recovery import RecoveryService
    from backend.app.notification_delivery.runner import require_sink
    config, source, cls, _ = contracts(); adapter = cls(config,source)
    with pytest.raises(ValueError): RecoveryService(None,adapter)
    with pytest.raises(RuntimeError): require_sink('EMAIL',adapter)
    with pytest.raises(RuntimeError): require_sink('TELEGRAM',adapter)


def test_connect_uses_certificate_validated_implicit_tls_and_fixed_configuration(monkeypatch):
    import ssl
    from backend.app.email_delivery.secure_smtp import SecureSMTP, SMTPConfig
    calls = []
    async def connect(host, port, **kwargs):
        calls.append((host, port, kwargs)); return object(), object()
    monkeypatch.setattr(asyncio, 'open_connection', connect)
    asyncio.run(SecureSMTP(SMTPConfig('smtp.example.com','sender@example.com'), None)._connect())
    host, port, kw = calls[0]
    assert host == kw['server_hostname'] == 'smtp.example.com' and port == 465
    assert kw['ssl'].verify_mode == ssl.CERT_REQUIRED and kw['ssl'].check_hostname
    assert kw['ssl'].minimum_version >= ssl.TLSVersion.TLSv1_2
    assert kw['limit'] == 1025 and kw['ssl_handshake_timeout'] == 30


def conversation(replies):
    from backend.app.email_delivery.secure_smtp import _SMTP
    class Reader:
        def __init__(self): self.lines = iter(replies)
        async def readline(self): return next(self.lines)
    class Writer:
        def __init__(self): self.writes = []; self.closed = False
        def write(self, data): self.writes.append(data)
        async def drain(self): pass
        def close(self): self.closed = True
    writer = Writer()
    return _SMTP(Reader(), writer), writer


def test_actual_protocol_handles_plain_auth_single_recipient_and_dot_stuffing():
    wire, writer = conversation([b'220 fictional\r\n', b'250-fictional\r\n', b'250 AUTH PLAIN\r\n',
        b'235 accepted\r\n', b'250 sender\r\n', b'250 recipient\r\n', b'354 body\r\n', b'250 queued\r\n'])
    async def run():
        await wire.ehlo(); await wire.login('synthetic', 'synthetic')
        assert await wire.sendmail('sender@example.com',['owner@example.com'],b'.line\r\n') == {}
        wire.close()
    asyncio.run(run())
    assert writer.writes[-1] == b'..line\r\n.\r\n' and writer.closed
    assert len([x for x in writer.writes if x == b'DATA\r\n']) == 1


@pytest.mark.parametrize('lines', [[b'250 x\n'], [b'250 '+b'x'*1024+b'\r\n'],
    [b'250-a\r\n',b'550 conflict\r\n'], [b'250-x\r\n']*33, [b''], [b'abc x\r\n']])
def test_response_parser_is_bounded_and_never_returns_raw_invalid_reply(lines):
    from backend.app.email_delivery.secure_smtp import _Rejected
    wire, _ = conversation(lines)
    with pytest.raises(_Rejected) as caught: asyncio.run(wire.reply())
    assert not str(caught.value)


def test_expired_proof_never_reads_credentials_or_starts_wire(monkeypatch):
    from dataclasses import replace
    config, source, cls, mail, _ = message()
    adapter = cls(config,source)
    async def fail(): pytest.fail('Expired proof reached transport')
    monkeypatch.setattr(adapter, '_client', fail)
    assert asyncio.run(adapter._submit_once(replace(mail, expires_at=datetime.now(UTC)-timedelta(seconds=1)))).status == 'EXPIRED'


def test_cancellation_closes_wire_and_does_not_allow_attempt_replay(monkeypatch):
    config, source, cls, mail, _ = message(); wire = Wire()
    async def cancel(*args): raise asyncio.CancelledError()
    wire.sendmail = cancel
    adapter = cls(config,source)
    async def client(): return wire
    monkeypatch.setattr(adapter, '_client', client)
    with pytest.raises(asyncio.CancelledError): asyncio.run(adapter._submit_once(mail))
    assert wire.closed and asyncio.run(adapter._submit_once(mail)).status == 'BLOCKED'


def test_unknown_native_provider_cannot_promote_fictional_result_or_change_bot_auth():
    from backend.app.notification_delivery.runner import require_sink
    from backend.app.auth.recovery import RecoveryService
    from backend.app.email_delivery.secure_smtp import SMTPReceipt
    # Different transport/result types must not acquire security or delivery authority.
    with pytest.raises(ValueError): RecoveryService(None, SimpleNamespace(submit=lambda _:SMTPReceipt('ACCEPTED_BY_SERVER')))
    with pytest.raises(RuntimeError): require_sink('TELEGRAM', SimpleNamespace(submit=lambda _: True))


def test_proof_deadline_cannot_be_extended_by_the_transport(monkeypatch):
    from dataclasses import replace
    config, source, cls, mail, _ = message()
    adapter = cls(config,source)
    async def fail(): pytest.fail('Unbounded proof reached transport')
    monkeypatch.setattr(adapter, '_client', fail)
    assert asyncio.run(adapter._submit_once(replace(mail,expires_at=datetime.now(UTC)+timedelta(hours=1)))).status == 'BLOCKED'


@pytest.mark.parametrize('purpose,token', [('VERIFY_EMAIL',None),('RESET_PASSWORD','bad'),('PASSWORD_CHANGED','s'*43),('OTHER','s'*43)])
def test_only_exact_existing_proof_purposes_and_token_shapes_are_renderable(purpose,token):
    _, _, _, render = contracts()
    with pytest.raises(ValueError): render(recipient='owner@example.com',purpose=purpose,token=token,
        attempt_id=uuid4(),expires_at=datetime.now(UTC)+timedelta(minutes=5))
