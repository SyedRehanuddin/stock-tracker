"""One-use email proofs. Only bounded fictional transport + guarded TEST DB can issue.

No raw credential queue, native sender, environment switch or production bypass.
Fictional token possession is recorded separately; it never establishes real email ownership.
"""
from collections import deque
from dataclasses import dataclass, field
from datetime import timedelta
import re
from sqlalchemy import func, select, update
from ..database.models import User, AccountStatus
from ..database.session import build_session_factory, session_scope
from ..email_delivery.transport import TransportOutcome, TransportResult
from .models import AuthSession, PasswordCredential
from .recovery_models import RecoveryChallenge, AccountEmailProof
from .recovery_schemas import RecoveryAccepted, VerificationStatus, ResetInput
from .security import new_token, token_digest, hash_password
from .service import AuthFailure

PURPOSES = {'VERIFY_EMAIL', 'RESET_PASSWORD'}


def challenge_digest(purpose, value):
    if purpose not in PURPOSES or not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_-]{43}', value):
        raise ValueError('Invalid account proof.')
    return token_digest('stocktracker/account-proof/v1\0' + purpose + '\0' + value)


@dataclass(frozen=True, repr=False)
class RecoveryMessage:
    recipient: str = field(repr=False)
    purpose: str
    token: str | None = field(default=None, repr=False)

    def __post_init__(self):
        if not re.fullmatch(r'[a-z0-9.!#$%&\x27*+/=?^_`{|}~-]{1,64}@example\.com', self.recipient):
            raise ValueError('Only fictional example.com recipients are permitted.')
        if self.purpose not in PURPOSES | {'PASSWORD_CHANGED'}:
            raise ValueError('Invalid account message purpose.')
        if self.purpose == 'PASSWORD_CHANGED':
            if self.token is not None: raise ValueError('A password-change notice cannot contain a credential.')
        else:
            challenge_digest(self.purpose, self.token)

    def __repr__(self): return f'RecoveryMessage(purpose={self.purpose})'


class FictionalRecoverySink:
    """Injected in-memory test email; never serializes tokens or opens a socket."""
    def __init__(self, *, capacity=100, outcomes=(TransportOutcome.ACCEPTED,)):
        if type(capacity) is not int or not 1 <= capacity <= 1000 or not outcomes or any(type(v) is not TransportOutcome for v in outcomes):
            raise ValueError('Invalid bounded fictional transport.')
        self._messages = deque(maxlen=capacity)
        self._outcomes = deque(outcomes)

    @property
    def messages(self): return tuple(self._messages)

    def submit(self, message):
        if type(message) is not RecoveryMessage: raise ValueError('Typed fictional message required.')
        self._messages.append(message)
        outcome = self._outcomes.popleft() if len(self._outcomes) > 1 else self._outcomes[0]
        return TransportResult(outcome)

    def __repr__(self): return f'FictionalRecoverySink(captured_count={len(self._messages)})'


def invalid_proof(): return AuthFailure(400, 'Proof is invalid, expired or no longer usable.')


class RecoveryService:
    def __init__(self, auth, transport=None, *, lifetime_seconds=600):
        if type(lifetime_seconds) is not int or not 60 <= lifetime_seconds <= 900:
            raise ValueError('Proof lifetime must be 60 to 900 seconds.')
        if transport is not None and type(transport) is not FictionalRecoverySink:
            raise ValueError('Only the explicit fictional transport is implemented.')
        self.auth, self.transport, self.lifetime = auth, transport, lifetime_seconds

    def _enabled(self):
        if self.transport is None: return False
        url = self.auth.engine.url
        if url.database != 'stocktracker_v2_test' or url.username != 'stocktracker_app' or url.host not in {'localhost', '127.0.0.1', '::1'}:
            raise AuthFailure(503, 'Account recovery delivery is disabled.')
        return True

    def status(self, token):
        if not self._enabled():
            self.auth.authenticate(token)
            return VerificationStatus()
        with session_scope(build_session_factory(self.auth.engine)) as session:
            owner = self.auth.authenticate_in_session(session, token).account
            proof = session.get(AccountEmailProof, owner.id)
            valid = proof is not None and proof.email_digest == token_digest(owner.email) and proof.origin == 'OFFLINE_FIXTURE'
            self.auth.authenticate_in_session(session, token)
            return VerificationStatus(offline_verified=valid, verified_at=proof.verified_at if valid else None)

    def request_reset(self, email, peer):
        return self._issue('RESET_PASSWORD', email, peer)

    def request_verification(self, token, peer):
        owner = self.auth.authenticate(token).account
        return self._issue('VERIFY_EMAIL', owner.email, peer, token)

    def _issue(self, purpose, email, peer, owner_token=None):
        # Default production behavior is identical for every syntactically valid
        # address: no account lookup, token generation, transport or DB mutation.
        if not self._enabled(): return RecoveryAccepted()
        self.auth.reserve(email, peer, 'proof_request')
        raw = new_token()
        with session_scope(build_session_factory(self.auth.engine)) as session:
            if owner_token is not None:
                principal = self.auth.authenticate_in_session(session, owner_token, lock=True)
                user = session.get(User, principal.account.id)
                if user.email != email: raise invalid_proof()
            else:
                user = session.scalar(select(User).where(User.email == email).with_for_update().execution_options(populate_existing=True))
            credential = session.get(PasswordCredential, user.id, populate_existing=True) if user else None
            if user is None or user.status != AccountStatus.ACTIVE or credential is None or not user.email.endswith('@example.com'):
                return RecoveryAccepted()
            now = session.scalar(select(func.clock_timestamp()))
            challenge = RecoveryChallenge(user_id=user.id, purpose=purpose, token_digest=challenge_digest(purpose, raw),
                email_digest=token_digest(user.email), credential_digest=token_digest(credential.password_hash),
                origin='OFFLINE_FIXTURE', state='PENDING', created_at=now, expires_at=now + timedelta(seconds=self.lifetime))
            session.add(challenge)
            session.flush()
            identity, recipient = challenge.id, user.email
        # The hash-only PENDING attempt is committed. No connection, account
        # lock or recoverable plaintext queue is retained during transport.
        # A crash here leaves an unusable PENDING proof, never an automatic retry.
        try:
            result = self.transport.submit(RecoveryMessage(recipient, purpose, raw))
            if type(result) is not TransportResult or result.externally_delivered: raise ValueError()
            outcome = result.outcome
        except Exception:
            outcome = TransportOutcome.AMBIGUOUS
        self._finish_issue(identity, outcome, owner_token)
        return RecoveryAccepted()

    def _finish_issue(self, identity, outcome, owner_token):
        with session_scope(build_session_factory(self.auth.engine)) as session:
            # Lock order matches consumption: owner, then challenge. Revalidate
            # identity and trusted time after I/O, not the earlier send snapshot.
            owner_id = session.scalar(select(RecoveryChallenge.user_id).where(RecoveryChallenge.id == identity))
            if owner_id is None: return
            user = session.scalar(select(User).where(User.id == owner_id).with_for_update()
                .execution_options(populate_existing=True))
            challenge = session.scalar(select(RecoveryChallenge).where(RecoveryChallenge.id == identity)
                .with_for_update().execution_options(populate_existing=True))
            if challenge is None or challenge.state != 'PENDING': return
            credential = session.get(PasswordCredential, owner_id, populate_existing=True)
            now = session.scalar(select(func.clock_timestamp()))
            valid = (user is not None and user.status == AccountStatus.ACTIVE and credential is not None
                and challenge.created_at <= now < challenge.expires_at
                and challenge.origin == 'OFFLINE_FIXTURE'
                and challenge.email_digest == token_digest(user.email)
                and challenge.credential_digest == token_digest(credential.password_hash))
            if owner_token is not None:
                try:
                    principal = self.auth.authenticate_in_session(session, owner_token, lock=True)
                    valid = valid and principal.account.id == owner_id
                except AuthFailure: valid = False
            newer = session.scalar(select(RecoveryChallenge.id).where(
                RecoveryChallenge.user_id == owner_id, RecoveryChallenge.purpose == challenge.purpose,
                RecoveryChallenge.id != identity, RecoveryChallenge.created_at >= challenge.created_at,
                RecoveryChallenge.state == 'FICTIONAL_ACCEPTED').limit(1))
            if not valid or newer is not None:
                challenge.state = 'SUPERSEDED'
            elif outcome == TransportOutcome.ACCEPTED:
                challenge.state = 'FICTIONAL_ACCEPTED'
                session.execute(update(RecoveryChallenge).where(RecoveryChallenge.user_id == owner_id,
                    RecoveryChallenge.purpose == challenge.purpose, RecoveryChallenge.id != identity,
                    RecoveryChallenge.created_at <= challenge.created_at,
                    RecoveryChallenge.state.in_(['PENDING','FICTIONAL_ACCEPTED'])).values(state='SUPERSEDED'))
            else:
                challenge.state = 'UNCERTAIN' if outcome == TransportOutcome.AMBIGUOUS else 'REJECTED'

    def confirm(self, token, raw, peer):
        owner = self.auth.authenticate(token).account
        self._consume('VERIFY_EMAIL', owner.email, raw, peer, owner_token=token)
        return self.status(token)

    def reset(self, email, raw, password, peer):
        try: data = ResetInput(email=email, token=raw, new_password=password)
        except ValueError: raise AuthFailure(422, 'Invalid account proof request.') from None
        self._consume('RESET_PASSWORD', data.email, data.token.get_secret_value(), peer,
                      password=data.new_password.get_secret_value())

    def _consume(self, purpose, email, raw, peer, *, owner_token=None, password=None):
        if not self._enabled(): raise AuthFailure(503, 'Account recovery delivery is disabled.')
        self.auth.reserve(email, peer, 'proof_consume')
        try: digest = challenge_digest(purpose, raw)
        except ValueError: raise invalid_proof() from None
        encoded = hash_password(password) if purpose == 'RESET_PASSWORD' else None
        with session_scope(build_session_factory(self.auth.engine)) as session:
            if owner_token is not None:
                principal = self.auth.authenticate_in_session(session, owner_token, lock=True)
                user = session.get(User, principal.account.id)
                if user.email != email: raise invalid_proof()
            else:
                user = session.scalar(select(User).where(User.email == email).with_for_update().execution_options(populate_existing=True))
            if user is None or user.status != AccountStatus.ACTIVE: raise invalid_proof()
            credential = session.get(PasswordCredential, user.id, populate_existing=True)
            challenge = session.scalar(select(RecoveryChallenge).where(RecoveryChallenge.user_id == user.id,
                RecoveryChallenge.token_digest == digest, RecoveryChallenge.purpose == purpose).with_for_update()
                .execution_options(populate_existing=True))
            # Recheck trusted database time and credential/email state AFTER locks.
            now = session.scalar(select(func.clock_timestamp()))
            if (challenge is None or credential is None or challenge.state != 'FICTIONAL_ACCEPTED'
                or challenge.origin != 'OFFLINE_FIXTURE' or challenge.expires_at <= now
                or challenge.created_at > now or challenge.consumed_at is not None
                or challenge.email_digest != token_digest(user.email)
                or challenge.credential_digest != token_digest(credential.password_hash)):
                raise invalid_proof()
            if purpose == 'VERIFY_EMAIL':
                proof = session.get(AccountEmailProof, user.id)
                if proof is None:
                    proof = AccountEmailProof(user_id=user.id); session.add(proof)
                proof.email_digest, proof.verified_at, proof.origin = token_digest(user.email), now, 'OFFLINE_FIXTURE'
            else:
                credential.password_hash = encoded
                session.execute(update(AuthSession).where(AuthSession.user_id == user.id, AuthSession.revoked_at.is_(None))
                    .values(revoked_at=func.greatest(AuthSession.created_at, now)))
                session.execute(update(RecoveryChallenge).where(RecoveryChallenge.user_id == user.id,
                    RecoveryChallenge.id != challenge.id, RecoveryChallenge.state.in_(['PENDING', 'FICTIONAL_ACCEPTED']))
                    .values(state='SUPERSEDED'))
            challenge.state, challenge.consumed_at = 'CONSUMED', now
            session.flush()
        if purpose == 'RESET_PASSWORD':
            # Fictional notice only, after commit; never includes a token/password.
            try: self.transport.submit(RecoveryMessage(email, 'PASSWORD_CHANGED'))
            except Exception: pass
