"""Quarantined SMTPS mechanics, not an activated sender or worker transport.

No provider is selected. Public submit fails before credential lookup or I/O.
Fictional recovery/outbox services deliberately reject this exact type. SMTP
acceptance is not recipient delivery and cannot become a usable proof here.
"""
import asyncio
import base64
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from email import policy
import re
import smtplib
import ssl
from time import monotonic
from uuid import UUID

from .policy import contact_digest


def address(value):
    contact_digest(value)
    if len(value) > 254 or len(value.split('@')[0]) > 64:
        raise ValueError('Bounded normalized mailbox required.')
    return value


@dataclass(frozen=True, repr=False)
class SMTPConfig:
    host: str
    sender: str
    port: int = 465
    timeout_seconds: int = 30

    def __post_init__(self):
        if (not isinstance(self.host, str) or len(self.host) > 253
                or not re.fullmatch(r'(?:[a-z][a-z0-9-]{0,62}\.){2,}[a-z]{2,63}', self.host)
                or type(self.port) is not int or self.port != 465
                or type(self.timeout_seconds) is not int or not 1 <= self.timeout_seconds <= 60):
            raise ValueError('Reviewed fixed DNS host and bounded implicit TLS configuration required.')
        address(self.sender)


@dataclass(frozen=True, repr=False)
class SMTPSecret:
    username: str = field(repr=False)
    password: str = field(repr=False)

    def __post_init__(self):
        if any(not isinstance(v, str) or not 1 <= len(v) <= 256 or not v.isascii()
               or any(ord(c) < 32 or ord(c) == 127 for c in v) for v in (self.username, self.password)):
            raise ValueError('Bounded private SMTP credential required.')


@dataclass(frozen=True, repr=False)
class SMTPMessage:
    recipient: str = field(repr=False)
    purpose: str
    token: str | None = field(repr=False)
    attempt_id: UUID
    expires_at: datetime

    def __post_init__(self):
        address(self.recipient)
        if (self.purpose not in {'VERIFY_EMAIL','RESET_PASSWORD','PASSWORD_CHANGED'}
                or type(self.attempt_id) is not UUID or not isinstance(self.expires_at, datetime)
                or self.expires_at.utcoffset() is None):
            raise ValueError('Exact expiring account message identity required.')
        if self.purpose == 'PASSWORD_CHANGED':
            if self.token is not None: raise ValueError('No secret in change notice.')
        else:
            from ..auth.recovery import challenge_digest
            challenge_digest(self.purpose, self.token)


def recovery_mail(*, recipient, purpose, token, attempt_id, expires_at):
    return SMTPMessage(recipient, purpose, token, attempt_id, expires_at)


@dataclass(frozen=True)
class SMTPReceipt:
    status: str
    recipient_delivered: bool = field(default=False, init=False)


class _Rejected(Exception):
    pass


class _SMTP:
    """One bounded text-only SMTP conversation; no smtplib audit/debug payloads."""
    def __init__(self, reader, writer):
        self.reader, self.writer = reader, writer

    async def reply(self):
        size = 0; code = None; lines = []
        for _ in range(32):
            line = await self.reader.readline()
            size += len(line)
            if (not line.endswith(b'\r\n') or len(line) > 1024 or size > 8192
                    or len(line) < 5 or not line[:3].isdigit() or line[3:4] not in {b' ', b'-'}):
                raise _Rejected()
            number = int(line[:3])
            if code is not None and number != code: raise _Rejected()
            code = number; lines.append(line[4:-2])
            if line[3:4] == b' ': return code, b'\n'.join(lines)
        raise _Rejected()

    async def command(self, value):
        self.writer.write(value + b'\r\n'); await self.writer.drain()
        return await self.reply()

    async def ehlo(self):
        if (await self.reply())[0] != 220: raise _Rejected()
        status, features = await self.command(b'EHLO stocktracker.local')
        if status != 250: raise _Rejected()
        # Do not fall back to plaintext or guess a provider's auth mechanism.
        if not any(line.upper().startswith(b'AUTH ') and b'PLAIN' in line.upper().split()[1:]
                   for line in features.split(b'\n')): raise _Rejected()
        return status, b''

    async def login(self, username, password):
        encoded = base64.b64encode(('\0'+username+'\0'+password).encode('ascii'))
        if (await self.command(b'AUTH PLAIN '+encoded))[0] != 235: raise _Rejected()

    async def sendmail(self, sender, recipients, message):
        if (await self.command(b'MAIL FROM:<'+sender.encode('ascii')+b'>'))[0] != 250: raise _Rejected()
        if (await self.command(b'RCPT TO:<'+recipients[0].encode('ascii')+b'>'))[0] not in {250,251}: raise _Rejected()
        if (await self.command(b'DATA'))[0] != 354: raise _Rejected()
        # No retry after DATA begins: dropped or malformed replies are ambiguous.
        try:
            self.writer.write(re.sub(br'(?m)^\.', b'..', message)+b'.\r\n')
            await self.writer.drain()
            if (await self.reply())[0] != 250: raise ValueError()
        except Exception:
            raise smtplib.SMTPDataError(0,b'') from None
        return {}

    def close(self):
        # Close locally; no QUIT exception may overwrite accepted DATA evidence.
        self.writer.close()


class SecureSMTP:
    def __init__(self, config, credentials):
        if type(config) is not SMTPConfig: raise ValueError('Typed sender configuration required.')
        self._config, self._credentials = config, credentials
        self._seen = set()

    def __repr__(self): return 'SecureSMTP(disabled=True)'

    def submit(self, message):
        raise RuntimeError('Native email delivery is disabled pending provider and authorization review.')

    async def _client(self):
        # There is intentionally no config/secret/environment activation switch.
        # A separately reviewed native integration must fix the approved host,
        # sender, consent, durable dispatch authority and genuine-proof provenance.
        raise RuntimeError('No approved SMTP provider is configured.')

    async def _connect(self):
        # Production-capable mechanics only; never called by public submit or _client.
        context = ssl.create_default_context()
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        reader, writer = await asyncio.open_connection(self._config.host, self._config.port,
            ssl=context, server_hostname=self._config.host, limit=1025,
            ssl_handshake_timeout=self._config.timeout_seconds)
        return _SMTP(reader, writer)

    async def _submit_once(self, message):
        if type(message) is not SMTPMessage: raise ValueError('Typed expiring message required.')
        if message.attempt_id in self._seen or len(self._seen) >= 100:
            return SMTPReceipt('BLOCKED')
        now = datetime.now(UTC)
        if message.expires_at <= now: return SMTPReceipt('EXPIRED')
        if message.expires_at > now+timedelta(minutes=15): return SMTPReceipt('BLOCKED')
        self._seen.add(message.attempt_id)  # Never replay after rejection, cancellation or uncertainty.
        deadline = monotonic()+self._config.timeout_seconds
        wire = None; transmitting = False
        try:
            async with asyncio.timeout(self._config.timeout_seconds):
                wire = await self._client()
                secret = self._credentials.resolve()
                if type(secret) is not SMTPSecret: raise _Rejected()
                if (await wire.ehlo())[0] != 250: raise _Rejected()
                await wire.login(secret.username, secret.password)
                if monotonic() >= deadline or message.expires_at <= datetime.now(UTC): raise _Rejected()
                mail = EmailMessage(policy=policy.SMTP)
                mail['From'], mail['To'] = self._config.sender, message.recipient
                mail['Subject'] = {'VERIFY_EMAIL':'Verify your StockTracker email',
                    'RESET_PASSWORD':'Reset your StockTracker password',
                    'PASSWORD_CHANGED':'Your StockTracker password changed'}[message.purpose]
                mail['Message-ID'] = f'<{message.attempt_id}@{self._config.sender.split("@")[1]}>'
                body = ('Your password changed. If this was not you, contact your account administrator.'
                    if message.purpose == 'PASSWORD_CHANGED' else
                    f'Enter this one-use code in StockTracker:\n\n{message.token}\n\n'
                    f'Expires at {message.expires_at.astimezone(UTC).isoformat()}.\n'
                    'Do not share this code. If you did not request it, ignore this message.')
                mail.set_content(body)
                encoded = mail.as_bytes()
                if len(encoded) > 8192: raise _Rejected()
                if monotonic() >= deadline: raise _Rejected()
                transmitting = True
                refused = await wire.sendmail(self._config.sender, [message.recipient], encoded)
                if refused or monotonic() >= deadline or message.expires_at <= datetime.now(UTC):
                    return SMTPReceipt('UNCERTAIN')
                return SMTPReceipt('ACCEPTED_BY_SERVER')
        except asyncio.CancelledError:
            # Durable caller must mark an interrupted started send uncertain.
            raise
        except (smtplib.SMTPAuthenticationError, _Rejected):
            return SMTPReceipt('UNCERTAIN' if transmitting else 'REJECTED')
        except Exception:
            return SMTPReceipt('UNCERTAIN')
        finally:
            if wire is not None:
                try: wire.close()
                except Exception: pass
