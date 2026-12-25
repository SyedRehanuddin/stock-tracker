"""Transactional authentication and PostgreSQL-backed attempt reservations."""
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID
from sqlalchemy import case, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from ..database.models import User, AccountRole, AccountStatus
from ..database.session import build_session_factory, session_scope
from ..tracker import limits as daily
from .models import UNKNOWN_PEER, AuthRateLimit, AuthSession, PasswordCredential
from .schemas import AccountResponse
from .security import HASHER, dummy_hash, hash_password, new_token, token_digest, verify_password

WINDOW_SECONDS = 900


class AuthFailure(Exception):
    def __init__(self, status: int, detail: str, headers=None):
        super().__init__(detail)
        self.status, self.detail, self.headers = status, detail, headers or {}


def unauthorized():
    return AuthFailure(401, 'Authentication required.', {'WWW-Authenticate':'Bearer'})


def rate_key(action: str, scope: str, value: str) -> str:
    return token_digest(action+'\0'+scope+'\0'+value)


def login_keys(email: str, peer: str):
    """The counters of wrong guesses for this address: from everywhere, and from this visitor."""
    return rate_key('login','account',email), rate_key('login','both',email+'\0'+peer)


@dataclass(frozen=True)
class Principal:
    account: AccountResponse
    session_id: UUID


class AuthService:
    def __init__(self, engine_factory, config_factory):
        self._engine_factory = engine_factory
        self._config_factory = config_factory

    @property
    def engine(self):
        return self._engine_factory()

    def reserve(self, email: str, peer: str, action: str) -> None:
        """Commit counters separately so failures/rollbacks cannot erase attempts.

        Sorted key order avoids lock inversion. Atomic UPSERT serializes concurrent
        workers even for new keys. Count all valid requests, not only failures.
        Saturate counts to avoid integer overflow; blocked calls never slide window.

        Signing in has one more counter, for this address from this visitor. It is asked first, so
        somebody who guesses is stopped before the owner of the address, who comes from elsewhere, is.
        Without a visitor's address everyone would share its counters, so then they are left out.
        """
        limits = {'login':(30,30), 'register':(3,15), 'reauth':(5,30),
                  'proof_request':(3,15), 'proof_consume':(5,30)}
        account_limit, peer_limit = limits[action]
        account = (rate_key(action,'account',email),account_limit)
        own = [(rate_key(action,'peer',peer),peer_limit)] if peer != UNKNOWN_PEER else []
        if action == 'login' and own:
            groups = [sorted([*own,(login_keys(email,peer)[1],5)]),[account]]
        else:
            groups = [sorted([*own,account])]
        blocked = False
        retry_after = 1
        with self.engine.begin() as connection:
            for key, limit in (bucket for group in groups if not blocked for bucket in group):
                now = func.clock_timestamp()
                expired = AuthRateLimit.window_started_at <= now - timedelta(seconds=WINDOW_SECONDS)
                statement = insert(AuthRateLimit).values(key_digest=key,window_started_at=now,attempts=1)
                statement = statement.on_conflict_do_update(index_elements=[AuthRateLimit.key_digest],set_={
                    'window_started_at':case((expired,now),else_=AuthRateLimit.window_started_at),
                    'attempts':case((expired,1),else_=func.least(AuthRateLimit.attempts+1,limit+1)),
                }).returning(AuthRateLimit.attempts,AuthRateLimit.window_started_at)
                count, started = connection.execute(statement).one()
                db_now = connection.scalar(select(func.clock_timestamp()))
                if count > limit:
                    blocked = True
                    retry_after = max(retry_after,int((started+timedelta(seconds=WINDOW_SECONDS)-db_now).total_seconds())+1)
        if blocked:
            raise AuthFailure(429,'Too many authentication attempts. Try again later.',{'Retry-After':str(retry_after)})

    def register(self, data, peer: str, *, daily_limit: int | None = None):
        self.reserve(data.email,peer,'register')
        encoded = hash_password(data.password.get_secret_value())
        with session_scope(build_session_factory(self.engine)) as session:
            try:
                user = User(email=data.email,role=AccountRole.MEMBER,status=AccountStatus.ACTIVE)
                session.add(user)
                session.flush()
                session.add(PasswordCredential(user_id=user.id,password_hash=encoded))
                session.flush()
                result = AccountResponse.model_validate(user)
                if daily_limit is not None and not daily.take_visitor(session,'accounts',peer,daily_limit):
                    raise AuthFailure(429,'Many accounts were made from your internet connection today. Try again tomorrow, or use another connection, such as mobile data.')
            except IntegrityError as error:
                original = getattr(error,'orig',None)
                constraint = getattr(getattr(original,'diag',None),'constraint_name',None)
                if getattr(original,'sqlstate',None)=='23505' and constraint=='uq_users_email':
                    raise AuthFailure(409,'Email is already registered.') from None
                raise
        return result

    def login(self, data, peer: str):
        return self._login(data, peer)

    def login_browser(self, data, peer: str, *, replace_token: str | None = None):
        return self._login(data, peer, replace_token=replace_token, account_result=True)

    def _login(self, data, peer: str, *, replace_token=None, account_result=False):
        self.reserve(data.email,peer,'login')
        # Prepare a matching-cost unknown-account path before accessing credentials.
        unused_hash = dummy_hash()
        issued = None
        with session_scope(build_session_factory(self.engine)) as session:
            replaced = None
            if replace_token is None:
                user = session.scalar(select(User).where(User.email==data.email).with_for_update()
                                      .execution_options(populate_existing=True))
            else:
                # Acquire all affected User locks in UUID order before session
                # locks. Cross-account browser login cannot invert lock order.
                old_owner = session.scalar(select(AuthSession.user_id).where(
                    AuthSession.token_digest == token_digest(replace_token)))
                new_owner = session.scalar(select(User.id).where(User.email == data.email))
                if old_owner is None:
                    raise unauthorized()
                ids = [old_owner] if new_owner is None else [old_owner, new_owner]
                locked = session.scalars(select(User).where(User.id.in_(ids)).order_by(User.id)
                    .with_for_update().execution_options(populate_existing=True)).all()
                user = next((row for row in locked if row.id == new_owner), None)
                previous_user = next((row for row in locked if row.id == old_owner), None)
                replaced = session.scalar(select(AuthSession).where(
                    AuthSession.token_digest == token_digest(replace_token), AuthSession.user_id == old_owner)
                    .with_for_update().execution_options(populate_existing=True))
                self._validate_locked(session, previous_user, replaced)
            # A joined credential can retain the statement snapshot from before
            # the User lock wait. Read it in a new statement after acquiring User.
            credential = None if user is None else session.get(PasswordCredential,user.id,populate_existing=True)
            encoded = unused_hash if credential is None else credential.password_hash
            valid = verify_password(encoded,data.password.get_secret_value())
            if user is not None and credential is not None and valid and user.status==AccountStatus.ACTIVE:
                if HASHER.check_needs_rehash(encoded):
                    credential.password_hash = hash_password(data.password.get_secret_value())
                now = session.scalar(select(func.clock_timestamp()))
                expires = now+timedelta(seconds=self._config_factory().session_seconds)
                token = new_token()
                if replaced is not None:
                    replaced.revoked_at = max(replaced.created_at, now)
                session.add(AuthSession(user_id=user.id,token_digest=token_digest(token),created_at=now,expires_at=expires))
                session.flush()
                issued = (token,expires,AccountResponse.model_validate(user)) if account_result else (token,expires)
        if issued is None:
            raise AuthFailure(401,'Invalid email or password.',{'WWW-Authenticate':'Bearer'})
        return issued

    def authenticate(self, token: str) -> Principal:
        with session_scope(build_session_factory(self.engine)) as session:
            return self.authenticate_in_session(session,token)

    def authenticate_in_session(self, session, token: str, *, lock: bool = False) -> Principal:
        """Validate in the caller's transaction; mutations lock user then session.

        Scalar IDs avoid stale identity-map state after waiting for concurrent
        disabling/revocation. Recheck expiry after acquiring the user lock.
        """
        conditions=(AuthSession.token_digest==token_digest(token),AuthSession.revoked_at.is_(None),
                    AuthSession.expires_at>func.clock_timestamp())
        if lock:
            user_id=session.scalar(select(AuthSession.user_id).where(*conditions))
            if user_id is None:raise unauthorized()
            user=session.scalar(select(User).where(User.id==user_id).with_for_update()
                                .execution_options(populate_existing=True))
            if user is None:raise unauthorized()
            auth_session=session.scalar(select(AuthSession).where(AuthSession.token_digest==token_digest(token),
                AuthSession.user_id==user.id).with_for_update().execution_options(populate_existing=True))
            self._validate_locked(session,user,auth_session)
            session_id=auth_session.id
        else:
            pair=session.execute(select(AuthSession,User).join(User,AuthSession.user_id==User.id)
                .where(*conditions,User.status==AccountStatus.ACTIVE)).one_or_none()
            if pair is None:raise unauthorized()
            auth_session,user=pair
            session_id=auth_session.id
        return Principal(AccountResponse.model_validate(user),session_id)

    @staticmethod
    def _validate_locked(session, user, auth_session):
        # Volatile WHERE clauses can be evaluated before a SELECT FOR UPDATE
        # wait when the locked row itself is unchanged. Check time afterwards.
        now=session.scalar(select(func.clock_timestamp()))
        if (user is None or user.status!=AccountStatus.ACTIVE or auth_session is None
            or auth_session.revoked_at is not None or auth_session.expires_at<=now):
            raise unauthorized()

    def logout(self, principal: Principal) -> None:
        with session_scope(build_session_factory(self.engine)) as session:
            user=session.scalar(select(User).where(User.id==principal.account.id).with_for_update()
                                .execution_options(populate_existing=True))
            auth_session=session.scalar(select(AuthSession).where(AuthSession.id==principal.session_id,
                AuthSession.user_id==principal.account.id).with_for_update().execution_options(populate_existing=True))
            self._validate_locked(session,user,auth_session)
            auth_session.revoked_at=max(auth_session.created_at,session.scalar(select(func.clock_timestamp())))
