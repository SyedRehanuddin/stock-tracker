"""Durable local quota transactions. No HTTP, credentials, renewal or top-ups.

Call reserve, then begin_dispatch. Only a True dispatch result authorizes a
future single attempt, and it is returned AFTER committing uncertain billing.
Replays never grant another dispatch. R3B must not send on commit errors.
"""
from contextlib import contextmanager
from dataclasses import asdict
from uuid import UUID
from sqlalchemy import func,select,text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from ..database.safety import assert_permissions
from ..database.session import build_engine
from .domain import PROVIDERS,Balance,FreeQuotaWindow,Receipt,State
from .models import ProviderQuotaWindow as Window,ProviderQuotaReservation as Reservation
from .usd import ClairUSDWindow, ClairFreeSingleRequest, FREE_SINGLE_ESTIMATE, ONE_USD, LEGACY_UNITS, USD_MICROS, USDBilling
from .asa_snapshot import ASAFreeCreditSnapshot, ASARetainedDebitSnapshot, ASA_FREE_SNAPSHOT

LOCK_NAMESPACE=734321
PROVIDER_LOCKS={'amazon-scraper-api':1,'clair':2}


class QuotaDenied(RuntimeError):
    """Static safe reason only; no account data or driver details."""
    def __init__(self,code):
        self.code=code
        super().__init__(code)


def _target(target,purpose):
    expected={'dev':'stocktracker_v2','test':'stocktracker_v2_test'}
    role='stocktracker_app' if purpose=='application' else 'stocktracker_migrator'
    if (target.name not in expected or target.database!=expected[target.name]
            or target.purpose!=purpose or target.role!=role
            or target.settings.url.host not in {'localhost','127.0.0.1','::1'}
            or target.settings.url.database!=target.database or target.settings.url.username!=role):
        raise QuotaDenied('UNSAFE_QUOTA_TARGET')


def _provider(provider):
    if not isinstance(provider,str) or provider not in PROVIDERS:raise ValueError('Unsupported quota provider')


@contextmanager
def _locked(engine,target,provider):
    _provider(provider)
    try:
        with Session(engine,expire_on_commit=False) as session, session.begin():
            connection=session.connection()
            assert_permissions(connection,target)
            # A stale repeatable-read snapshot could miss reservations committed
            # while waiting for the provider lock. Refuse that isolation level.
            if session.scalar(text('SHOW transaction_isolation'))!='read committed':
                raise QuotaDenied('UNSAFE_TRANSACTION_ISOLATION')
            session.execute(text('SELECT pg_advisory_xact_lock(:namespace,:provider)'),
                {'namespace':LOCK_NAMESPACE,'provider':PROVIDER_LOCKS[provider]})
            now=session.scalar(text('SELECT clock_timestamp()'))
            yield session,now
    except SQLAlchemyError:
        raise QuotaDenied('QUOTA_DATABASE_UNAVAILABLE') from None


def provision_window(target,policy):
    """Explicit trusted operator attestation, never called automatically.

    Account evidence must be established out-of-band. A numeric advertised grant
    is insufficient. App credentials cannot create/change these definitions.
    """
    _target(target,'migration')
    if type(policy) not in {FreeQuotaWindow,ClairUSDWindow,ClairFreeSingleRequest,ASAFreeCreditSnapshot,ASARetainedDebitSnapshot}:raise ValueError('Verified free window required')
    engine=build_engine(target.settings)
    try:
        with _locked(engine,target,policy.provider_id) as (session,now):
            if policy.verified_at>now:raise QuotaDenied('FUTURE_VERIFICATION')
            if type(policy) in {ASAFreeCreditSnapshot,ASARetainedDebitSnapshot}:
                from datetime import timedelta
                if now-policy.verified_at>timedelta(seconds=60) or policy.expires_at<=now:
                    raise QuotaDenied('ASA_SNAPSHOT_NOT_FRESH')
            previous_end=session.scalar(select(func.max(Window.ends_at)).where(Window.provider_id==policy.provider_id))
            if previous_end is not None and policy.starts_at<previous_end:
                raise QuotaDenied('OVERLAPPING_OR_TOP_UP_WINDOW')
            held=None
            if type(policy) is ASARetainedDebitSnapshot:
                from .controls import ProviderExecutionControl
                from ..real_checks.asa_successor import retained_asa_debit
                control=session.get(ProviderExecutionControl,policy.provider_id)
                proof=retained_asa_debit(session,policy.retained_job_id,policy.retained_debit_id,now)
                if (proof is None or control is None or control.enabled or control.revision!=policy.stopped_revision
                        or control.window_id!=proof.window_id):
                    raise QuotaDenied('ASA_RETAINED_DEBIT_STOP_REVIEW_REQUIRED')
                from ..real_checks.models import RealCheckJob
                from ..real_checks.one_shot_models import ClairOneShotAuthorization
                old=session.get(RealCheckJob,policy.retained_job_id)
                auth=session.get(ClairOneShotAuthorization,old.id)
                if (policy.verified_at<max(old.finished_at+timedelta(seconds=90),auth.expires_at)
                        or policy.evidence_id in {auth.evidence_id,session.get(Window,auth.window_id).evidence_id}):
                    raise QuotaDenied('ASA_FRESH_SUCCESSOR_EVIDENCE_REQUIRED')
                held=proof.id
            _prior_billing(session,policy.provider_id,policy.starts_at,policy.verified_at,held=held)
            values = (policy.window_values() if type(policy) in {ClairUSDWindow,ClairFreeSingleRequest,ASAFreeCreditSnapshot,ASARetainedDebitSnapshot}
                      else dict(asdict(policy),unit_cost=policy.unit_cost,billing_unit=LEGACY_UNITS))
            row=Window(**values)
            session.add(row);session.flush();identifier=row.id
        return identifier
    finally:engine.dispose()


def _prior_billing(session,provider,starts_at,verified_at,*,held=None):
    prior=select(Reservation).join(Window,Reservation.window_id==Window.id).where(
        Window.provider_id==provider,Window.starts_at<starts_at)
    uncertain=prior.where(Reservation.state==State.UNCERTAIN)
    if held is not None:uncertain=uncertain.where(Reservation.id!=held)
    if session.scalar(uncertain.limit(1)) is not None:
        raise QuotaDenied('PRIOR_WINDOW_BILLING_UNCERTAIN')
    if session.scalar(prior.where(Reservation.state==State.CHARGED,
                                 Reservation.settled_at>verified_at).limit(1)) is not None:
        raise QuotaDenied('PRIOR_BILLING_REQUIRES_FRESH_VERIFICATION')


def _active(session,provider,now):
    candidates=session.scalars(select(Window).where(Window.provider_id==provider,
        Window.starts_at<=now,Window.ends_at>now)).all()
    if len(candidates)!=1:raise QuotaDenied('NO_UNAMBIGUOUS_VERIFIED_WINDOW')
    window=candidates[0]
    if (not window.entitlement_verified or not window.boundary_verified or not window.paid_spend_blocked
            or not window.verified_at<=now<window.verified_until):
        raise QuotaDenied('QUOTA_VERIFICATION_EXPIRED_OR_MISSING')
    held=None
    if window.asa_retained_job_id is not None:
        from ..real_checks.asa_successor import window_hold
        held=window_hold(session,window,now)
        if held is None:raise QuotaDenied('ASA_RETAINED_DEBIT_PROOF_CHANGED')
    _prior_billing(session,provider,window.starts_at,window.verified_at,held=held)
    return window


def _balance(session,window):
    used=session.scalar(select(func.coalesce(func.sum(Reservation.units),0)).where(
        Reservation.window_id==window.id,Reservation.state!=State.RELEASED))
    if used>window.cap:raise QuotaDenied('QUOTA_INTEGRITY_FAILURE')
    return Balance(window.id,window.cap,used,window.cap-used,window.billing_unit)


def _row(session,provider,key):
    return session.scalar(select(Reservation).where(Reservation.provider_id==provider,Reservation.request_id==key))


def _receipt(row,replayed=False):
    return Receipt(row.id,row.window_id,row.request_id,row.provider_id,row.units,State(row.state),replayed,row.billing_unit)


def _provider_idle(session, provider, now):
    from datetime import timedelta
    held=None
    if provider=='amazon-scraper-api':
        window=_active(session,provider,now)
        if window.asa_retained_job_id is not None:
            from ..real_checks.asa_successor import window_hold
            held=window_hold(session,window,now)
    uncertain=select(Reservation.id).where(Reservation.provider_id==provider,Reservation.state==State.UNCERTAIN)
    if held is not None:uncertain=uncertain.where(Reservation.id!=held)
    if session.scalar(uncertain.limit(1)):
        raise QuotaDenied('PROVIDER_BILLING_RECONCILIATION_REQUIRED')
    last = session.scalar(select(func.max(Reservation.dispatched_at)).where(Reservation.provider_id == provider))
    if last is not None and now < last + timedelta(seconds=90):
        raise QuotaDenied('PROVIDER_RATE_LIMIT')


class QuotaLedger:
    def __init__(self,target):
        _target(target,'application')
        self._target=target
        self._engine=build_engine(target.settings)

    def __enter__(self):return self
    def __exit__(self,*args):self._engine.dispose()

    def _run(self,provider,operation):
        with _locked(self._engine,self._target,provider) as (session,now):result=operation(session,now)
        return result  # Commit completed, including before dispatch permission.

    @staticmethod
    def _key(key):
        if not isinstance(key,UUID):raise ValueError('Server-generated UUID request identity required')

    def reserve(self,provider,key):
        self._key(key)
        def operation(session,now):
            existing=_row(session,provider,key)
            if existing is not None:return _receipt(existing,True)
            window=_active(session,provider,now)
            if (window.evidence_mode in {FREE_SINGLE_ESTIMATE,ASA_FREE_SNAPSHOT} and session.scalar(select(Reservation.id)
                    .where(Reservation.window_id==window.id).limit(1)) is not None):
                raise QuotaDenied('SINGLE_REQUEST_ALREADY_RESERVED')
            if _balance(session,window).remaining<window.unit_cost:raise QuotaDenied('FREE_QUOTA_EXHAUSTED')
            row=Reservation(window_id=window.id,request_id=key,provider_id=provider,
                units=window.unit_cost,billing_unit=window.billing_unit,state=State.RESERVED,created_at=now)
            session.add(row);session.flush()
            return _receipt(row)
        return self._run(provider,operation)

    def begin_dispatch(self,provider,key):
        """Reserve uncertain billing durably; no actual provider call occurs."""
        self._key(key)
        def operation(session,now):
            row=_row(session,provider,key)
            if row is None:raise QuotaDenied('RESERVATION_NOT_FOUND')
            if row.state!=State.RESERVED:return False
            window=_active(session,provider,now)
            if window.id!=row.window_id:raise QuotaDenied('RESERVATION_WINDOW_EXPIRED')
            _balance(session,window)
            row.state=State.UNCERTAIN;row.dispatched_at=now;row.settled_at=now
            session.flush()
            return True
        return self._run(provider,operation)

    def settle(self,provider,key,outcome,*,not_sent=False):
        self._key(key)
        outcome=State(outcome)
        if outcome==State.RESERVED:raise ValueError('Settlement outcome required')
        if outcome==State.RELEASED and not_sent is not True:raise QuotaDenied('PROOF_NOT_SENT_REQUIRED')
        def operation(session,now):
            row=_row(session,provider,key)
            if row is None:raise QuotaDenied('RESERVATION_NOT_FOUND')
            if row.state==outcome:return _receipt(row,True)
            if (row.state in (State.RELEASED,State.CHARGED)
                    or (outcome==State.RELEASED and row.state!=State.RESERVED)
                    or (outcome==State.CHARGED and row.dispatched_at is None)):
                raise QuotaDenied('SETTLEMENT_CONFLICT_OR_UNCERTAIN_BILLING')
            row.state=outcome;row.settled_at=now;session.flush()
            return _receipt(row)
        return self._run(provider,operation)

    def balance(self,provider):
        return self._run(provider,lambda session,now:_balance(session,_active(session,provider,now)))

    def provider_preflight(self, provider, *, revision=None):
        from .controls import _control
        def operation(session, now):
            control = _control(session, provider, now, revision=revision)
            window = _active(session, provider, now)
            if _balance(session, window).remaining < window.unit_cost:
                raise QuotaDenied('FREE_QUOTA_EXHAUSTED')
            _provider_idle(session, provider, now)
            return control.revision
        return self._run(provider, operation)

    def provider_authorized(self, provider, revision):
        from .controls import _control
        return self._run(provider, lambda session, now: _control(session, provider, now, revision=revision).revision)

    def expected_provider_remaining(self, provider, revision):
        from .controls import _control
        def operation(session, now):
            _control(session, provider, now, revision=revision)
            window = _active(session, provider, now)
            if window.billing_unit != LEGACY_UNITS:
                raise QuotaDenied('USD_BALANCE_IS_NOT_REQUEST_CREDITS')
            dispatched = session.scalar(select(func.coalesce(func.sum(Reservation.units), 0)).where(
                Reservation.window_id == window.id, Reservation.dispatched_at.is_not(None)))
            return window.verified_remaining - dispatched
        return self._run(provider, operation)

    def expected_provider_usd(self, provider, revision):
        from .controls import _control
        def operation(session, now):
            _control(session,provider,now,revision=revision)
            window = _active(session,provider,now)
            if provider != 'clair' or window.billing_unit != USD_MICROS:
                raise QuotaDenied('VERIFIED_USD_WINDOW_REQUIRED')
            dispatched = session.scalar(select(func.coalesce(func.sum(Reservation.units),0)).where(
                Reservation.window_id == window.id,Reservation.dispatched_at.is_not(None)))
            # An estimate is never an exact reconciliation baseline. The sole
            # response must still fit the Free grant after its authorized debit.
            remaining = (ONE_USD-window.unit_cost if window.evidence_mode == FREE_SINGLE_ESTIMATE
                         else window.verified_remaining-dispatched)
            return USDBilling(window.unit_cost,remaining,window.id,window.evidence_mode)
        return self._run(provider,operation)

    def begin_provider_dispatch(self, provider, key, revision):
        """Same committed debit protocol, plus stop/rate/uncertainty checks.

        One attempt per 90 seconds across all local keys/workers/windows; any
        unresolved request blocks new provider work. No sleeping or retry loop.
        """
        from .controls import _control
        self._key(key)
        def operation(session, now):
            control = _control(session, provider, now, revision=revision)
            row = _row(session, provider, key)
            if row is None: raise QuotaDenied('RESERVATION_NOT_FOUND')
            if row.state != State.RESERVED: return False
            if row.window_id != control.window_id: raise QuotaDenied('RESERVATION_WINDOW_EXPIRED')
            _balance(session, _active(session, provider, now))
            _provider_idle(session, provider, now)
            row.state = State.UNCERTAIN; row.dispatched_at = row.settled_at = now
            session.flush(); return True
        return self._run(provider, operation)
