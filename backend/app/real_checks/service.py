"""Short, committed offline lifecycle transactions. No dispatch or result writer.

record_dispatch_intent is only a durable ambiguity marker, NOT permission to
send. Future execution must additionally commit QuotaLedger.begin_dispatch.
complete_offline exercises fencing/revalidation only; it cannot accept a result,
advance a subscription, persist observations or generate events. A future writer
must live inside this same guarded transaction, never after an authorization read.
"""
from contextlib import contextmanager
from datetime import timedelta
import hashlib
import hmac
import secrets
from uuid import UUID, uuid4

from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from ..database.models import (AccountStatus, ObservationStream, Product,
                               SubscriptionStatus, User, UserSettings, UserSubscription)
from ..database.safety import assert_permissions
from ..database.session import build_engine
from ..notifications.coordination import coordinate
from ..observations.tracking import _context, _offer_key, encode_scope
from ..providers.amazon.mapping import BASELINES, supported_scope
from ..providers.amazon.transport import ProductRequest
from ..providers import ProductIdentity
from ..quotas.models import ProviderQuotaReservation
from .domain import Claim, MAX_GENERATION
from .models import RealCheckJob as Job
from .one_shot_models import ClairOneShotAuthorization

LOCK_KEY = 8382745113


class JobDenied(RuntimeError):
    """Static safe lifecycle failures; no SQL, tokens, URLs or private details."""


def _uuid(value):
    if not isinstance(value, UUID):
        raise ValueError('Typed lifecycle identity required')


def _bound(value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValueError('Bounded lifecycle option required')


class RealCheckJobs:
    def __init__(self, target):
        expected = {'dev': 'stocktracker_v2', 'test': 'stocktracker_v2_test'}
        if (target.name not in expected or target.database != expected[target.name]
                or target.purpose != 'application' or target.role != 'stocktracker_app'
                or target.settings.url.host not in {'localhost', '127.0.0.1', '::1'}
                or target.settings.url.database != target.database
                or target.settings.url.username != target.role):
            raise JobDenied('UNSAFE_JOB_TARGET')
        self._target = target
        self._engine = build_engine(target.settings)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self._engine.dispose()

    @contextmanager
    def _transaction(self):
        try:
            with Session(self._engine, expire_on_commit=False) as session, session.begin():
                connection = session.connection()
                assert_permissions(connection, self._target)
                if session.scalar(text('SHOW transaction_isolation')) != 'read committed':
                    raise JobDenied('UNSAFE_JOB_ISOLATION')
                session.execute(text("SET LOCAL lock_timeout='2s'"))
                session.execute(text("SET LOCAL statement_timeout='10s'"))
                # Same FIRST lock as existing eligibility writers/mock scheduler.
                # Serializes only these short database sections, never slow work.
                coordinate(session)
                session.execute(text('SELECT pg_advisory_xact_lock(:key)'), {'key': LOCK_KEY})
                yield session
        except SQLAlchemyError:
            raise JobDenied('JOB_DATABASE_UNAVAILABLE') from None

    @staticmethod
    def _now(session):
        return session.scalar(select(func.clock_timestamp()))

    @staticmethod
    def _stream(session, identifier, *, lock_product=False, baselines=BASELINES):
        stream = session.get(ObservationStream, identifier, populate_existing=True)
        if stream is None:
            raise ValueError('Existing immutable tracking stream required')
        query = select(Product).where(Product.id == stream.product_id)
        if lock_product:
            query = query.with_for_update()
        product = session.scalar(query.execution_options(populate_existing=True))
        if product is None:
            raise ValueError('Existing tracking product required')
        context = _context(product)
        if (stream.simulated or stream.namespace != product.namespace
                or stream.external_id != product.external_id
                or stream.tracking_context != encode_scope(context.tracking)
                or stream.offer_key != _offer_key(context)
                or stream.offer_seller_id != context.seller_id
                or stream.offer_condition != context.condition
                or context.seller_id is not None or context.condition is not None
                or stream.provider_id not in baselines
                or stream.baseline_version != baselines[stream.provider_id]
                or not supported_scope(ProductRequest(stream.provider_id,
                    ProductIdentity(product.namespace, product.external_id), context))):
            raise ValueError('Unsupported or mismatched offline job context')
        return stream, product

    def enqueue(self, stream_id):
        """Idempotently admit an existing stream, not a product/API or a new cycle.

        A terminal slot is NEVER automatically reset. R4B must define recurring
        completion/admission and billing reconciliation before execution exists.
        """
        _uuid(stream_id)
        with self._transaction() as session:
            self._stream(session, stream_id, lock_product=True)
            session.execute(insert(Job).values(stream_id=stream_id, request_id=uuid4(), state='READY')
                            .on_conflict_do_nothing(constraint='uq_real_check_jobs_stream'))
            identifier = session.scalar(select(Job.id).where(Job.stream_id == stream_id))
        return identifier

    @staticmethod
    def _eligible(now):
        return (User.status == AccountStatus.ACTIVE,
                UserSubscription.status == SubscriptionStatus.ACTIVE,
                UserSubscription.next_check_at <= now,
                UserSubscription.check_interval_seconds > 0,
                func.coalesce(UserSettings.paused, False).is_(False))

    @staticmethod
    def _owner(session, user_id, subscription_id, product_id):
        user = session.scalar(select(User).where(User.id == user_id).with_for_update()
                              .execution_options(populate_existing=True))
        settings = session.scalar(select(UserSettings).where(UserSettings.user_id == user_id)
                                  .with_for_update().execution_options(populate_existing=True))
        # User -> settings -> product -> subscription is the existing lock order.
        session.scalar(select(Product).where(Product.id == product_id).with_for_update())
        subscription = session.scalar(select(UserSubscription).where(
            UserSubscription.id == subscription_id, UserSubscription.user_id == user_id,
            UserSubscription.product_id == product_id).with_for_update()
            .execution_options(populate_existing=True))
        return user, settings, subscription

    def claim(self, *, lease_seconds=30):
        return self._claim(lease_seconds=lease_seconds, kind='LIFECYCLE')

    def _claim(self, *, lease_seconds, kind):
        _bound(lease_seconds, 5, 300)
        result = None
        with self._transaction() as session:
            now = self._now(session)
            candidate = session.execute(select(Job, ObservationStream, UserSubscription, User)
                .join(ObservationStream, Job.stream_id == ObservationStream.id)
                .join(UserSubscription, UserSubscription.product_id == ObservationStream.product_id)
                .join(User, User.id == UserSubscription.user_id)
                .outerjoin(UserSettings, UserSettings.user_id == User.id)
                .where(Job.state == 'READY', Job.kind == kind, *self._eligible(now))
                .where(~select(ClairOneShotAuthorization.job_id).where(
                    ClairOneShotAuthorization.job_id==Job.id).exists())
                .order_by(User.real_check_turn, UserSubscription.next_check_at,
                          User.id, UserSubscription.id, Job.id).limit(1)).first()
            if candidate is not None:
                job, stream, subscription, user = candidate
                if kind in {'OFFLINE_EXECUTION', 'PROVIDER_EXECUTION'}:
                    from .beneficiaries import lock_graph
                    lock_graph(session, stream.product_id)
                user, settings, subscription = self._owner(session, user.id, subscription.id, stream.product_id)
                self._stream(session, stream.id)
                job = session.scalar(select(Job).where(Job.id == job.id).with_for_update()
                                     .execution_options(populate_existing=True))
                now = self._now(session)
                # Eligibility writers are frozen by coordination through commit.
                if (user.status == AccountStatus.ACTIVE and subscription is not None
                        and subscription.status == SubscriptionStatus.ACTIVE
                        and subscription.next_check_at <= now
                        and not (settings is not None and settings.paused)):
                    turn = session.scalar(select(func.coalesce(func.max(User.real_check_turn), 0)))
                    if turn >= MAX_GENERATION or job.generation >= MAX_GENERATION:
                        raise JobDenied('JOB_COUNTER_REQUIRES_REVIEW')
                    token = secrets.token_urlsafe(32)
                    user.real_check_turn = turn + 1
                    job.state = 'LEASED'; job.generation += 1
                    job.claim_digest = hashlib.sha256(token.encode('ascii')).hexdigest()
                    job.claimed_at = now; job.lease_expires_at = now + timedelta(seconds=lease_seconds)
                    job.sponsor_id = user.id; job.subscription_id = subscription.id
                    job.subscription_updated_at = subscription.updated_at
                    job.settings_updated_at = settings.updated_at if settings else None
                    session.flush()
                    if kind in {'OFFLINE_EXECUTION', 'PROVIDER_EXECUTION'}:
                        from .beneficiaries import capture
                        capture(session, job, stream.product_id, now)
                        session.flush()
                    result = Claim(job.id, job.stream_id, job.request_id, job.generation,
                                   token, job.lease_expires_at)
        # Only AFTER a successful commit can a worker possess a claim.
        return result

    @staticmethod
    def _matches(job, claim, now):
        return (job is not None and job.state in {'LEASED', 'INTENT'}
                and job.stream_id == claim.stream_id and job.request_id == claim.request_id
                and job.generation == claim.generation and job.lease_expires_at > now
                and job.lease_expires_at == claim.expires_at
                and hmac.compare_digest(job.claim_digest,
                    hashlib.sha256(claim.token.encode('ascii')).hexdigest()))

    @staticmethod
    def _billing(session, job):
        provider = session.get(ObservationStream, job.stream_id).provider_id
        return session.scalar(select(ProviderQuotaReservation.state).where(
            ProviderQuotaReservation.provider_id == provider,
            ProviderQuotaReservation.request_id == job.request_id))

    @staticmethod
    def _terminal(job, state, now):
        job.state = state; job.finished_at = now
        job.claim_digest = None; job.claimed_at = None; job.lease_expires_at = None

    def _guard(self, session, claim, *, kind='LIFECYCLE'):
        if not isinstance(claim, Claim):
            raise ValueError('Typed claim required')
        job = session.get(Job, claim.job_id)
        if job is None or job.kind != kind or not self._matches(job, claim, self._now(session)):
            return None
        stream = session.get(ObservationStream, job.stream_id)
        user, settings, subscription = self._owner(session, job.sponsor_id, job.subscription_id, stream.product_id)
        job = session.scalar(select(Job).where(Job.id == job.id).with_for_update()
                             .execution_options(populate_existing=True))
        now = self._now(session)
        if not self._matches(job, claim, now):
            return None
        try:
            self._stream(session, stream.id)
            valid_context = True
        except ValueError:
            valid_context = False
        authorized = valid_context and self._authorized(session, job, now, user, settings, subscription)
        if not authorized:
            billing = self._billing(session, job)
            state = 'RECONCILE' if job.dispatch_intent_at is not None or billing not in {None, 'RESERVED'} else 'CANCELED'
            self._terminal(job, state, now)
            return None
        return job

    def _authorized(self, session, job, now, user, settings, subscription):
        return (user is not None and user.status == AccountStatus.ACTIVE
            and subscription is not None and subscription.status == SubscriptionStatus.ACTIVE
            and subscription.next_check_at <= now
            and subscription.updated_at == job.subscription_updated_at
            and (settings is None or not settings.paused)
            and (settings.updated_at if settings else None) == job.settings_updated_at)

    def record_dispatch_intent(self, claim):
        """Commit ambiguity before ANY future quota dispatch. Sends nothing."""
        accepted = False
        with self._transaction() as session:
            job = self._guard(session, claim)
            if job is not None and job.state == 'LEASED':
                # An independently marked debit cannot authorize another send.
                if self._billing(session, job) not in {None, 'RESERVED'}:
                    self._terminal(job, 'RECONCILE', self._now(session))
                else:
                    job.state = 'INTENT'; job.dispatch_intent_at = self._now(session)
                    accepted = True
        return accepted

    def complete_offline(self, claim):
        """Terminal fencing proof ONLY, no result input, observations or due advance."""
        accepted = False
        with self._transaction() as session:
            job = self._guard(session, claim)
            if job is not None:
                self._terminal(job, 'VALIDATED_OFFLINE', self._now(session))
                accepted = True
        return accepted

    def recover(self, *, limit=100):
        """Bounded lease recovery, never reserve/settle/refund or reset a terminal slot."""
        _bound(limit, 1, 100)
        result = {'ready': 0, 'reconcile': 0}
        with self._transaction() as session:
            jobs = session.scalars(select(Job).where(Job.state.in_(['LEASED', 'INTENT']),
                Job.lease_expires_at <= self._now(session)).order_by(Job.lease_expires_at, Job.id)
                .limit(limit).with_for_update()).all()
            for job in jobs:
                if job.dispatch_intent_at is not None or self._billing(session, job) not in {None, 'RESERVED'}:
                    self._terminal(job, 'RECONCILE', self._now(session)); result['reconcile'] += 1
                else:
                    if session.get(ClairOneShotAuthorization,job.id) is not None:
                        self._terminal(job,'CANCELED',self._now(session))
                        continue
                    job.state = 'READY'; job.claim_digest = None
                    job.claimed_at = None; job.lease_expires_at = None
                    job.sponsor_id = None; job.subscription_id = None
                    job.subscription_updated_at = None; job.settings_updated_at = None
                    result['ready'] += 1
        return result
