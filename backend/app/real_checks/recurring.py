"""Explicit offline cycle admission and fenced atomic observation completion."""
from datetime import timedelta
from uuid import uuid4
from sqlalchemy import func, select

from ..database.models import ObservationStream, StockCheckAttempt, User, UserSettings, UserSubscription
from ..observations.tracking import _context, save_observation
from ..providers import Availability, ProductIdentity, StockResult
from ..providers.amazon.transport import ProductRequest
from ..quotas.domain import PROVIDERS
from ..quotas.models import ProviderQuotaReservation
from ..scheduler.policy import next_due
from .beneficiaries import current, lock_graph
from .domain import Claim, MAX_GENERATION
from .models import RealCheckBeneficiary, RealCheckJob as Job
from .service import JobDenied, RealCheckJobs, _uuid

UNRESOLVED_STATES = ('READY', 'LEASED', 'INTENT', 'RECONCILE', 'VALIDATED_OFFLINE')


class RecurringChecks(RealCheckJobs):
    KIND = 'OFFLINE_EXECUTION'

    def _source_origin(self):
        return 'OFFLINE_FIXTURE'

    def _validate_completion(self, session, job, now, debit):
        if job.kind != 'OFFLINE_EXECUTION' or job.source_origin != 'OFFLINE_FIXTURE':
            raise JobDenied('OFFLINE_COMPLETION_ORIGIN_REQUIRED')

    def _valid_debit(self, session, debit, provider):
        return debit.billing_unit == 'LEGACY_UNITS' and debit.units == PROVIDERS[provider][1]

    def _beneficiaries(self, session, job, product_id, now):
        return current(session,job,product_id,now)

    def _advance_schedule(self, session, job):
        return True

    def _record_alert_decisions(self, session, job, product, stream, row, beneficiaries):
        if self.KIND == 'OFFLINE_EXECUTION':
            from ..events.tracking_storage import record_decisions
            record_decisions(session, job, product, stream, row)

    def admit(self, stream_id):
        """New retained row/UUID only for a due, safely closed predecessor.

        No loop, provider registry or worker invokes this automatically. A canceled
        unsent cycle imposes 30 seconds of cooldown; uncertain/proof-only cycles
        block admission until a separate reviewed reconciliation process exists.
        """
        _uuid(stream_id)
        identifier = None
        with self._transaction() as session:
            stream, product = self._stream(session, stream_id, lock_product=True)
            unresolved = session.scalar(select(Job).where(Job.stream_id == stream_id,
                Job.state.in_(UNRESOLVED_STATES)))
            if unresolved is not None:
                return unresolved.id
            now = self._now(session)
            due = session.scalar(select(UserSubscription.id).join(User, User.id == UserSubscription.user_id)
                .outerjoin(UserSettings, UserSettings.user_id == User.id)
                .where(UserSubscription.product_id == product.id, *self._eligible(now)).limit(1))
            if due is None:
                return None
            last = session.scalar(select(Job).where(Job.stream_id == stream_id)
                .order_by(Job.cycle_number.desc()).limit(1))
            if last is not None:
                if last.state not in {'COMPLETED', 'CANCELED'}:
                    raise JobDenied('UNSAFE_CYCLE_PREDECESSOR')
                if last.state == 'CANCELED':
                    if last.dispatch_intent_at is not None or self._billing(session, last) not in {None, 'RESERVED'}:
                        raise JobDenied('CANCELED_BILLING_REQUIRES_REVIEW')
                    if now < last.finished_at + timedelta(seconds=30): return None
                if last.cycle_number >= MAX_GENERATION: raise JobDenied('CYCLE_COUNTER_REQUIRES_REVIEW')
            row = Job(stream_id=stream_id, request_id=uuid4(), kind=self.KIND, source_origin=self._source_origin(),
                      cycle_number=1 if last is None else last.cycle_number + 1,
                      state='READY', created_at=now)
            session.add(row); session.flush(); identifier = row.id
        return identifier

    def claim_execution(self, *, lease_seconds=30):
        return self._claim(lease_seconds=lease_seconds, kind=self.KIND)

    def execution_request(self, claim):
        request = None
        with self._transaction() as session:
            job = self._guard(session, claim, kind=self.KIND)
            if job is not None and job.state == 'LEASED':
                stream, product = self._stream(session, job.stream_id)
                request = ProductRequest(stream.provider_id,
                    ProductIdentity(product.namespace, product.external_id), _context(product))
        return request

    def record_execution_intent(self, claim):
        accepted = False
        with self._transaction() as session:
            job = self._guard(session, claim, kind=self.KIND)
            if job is not None and job.state == 'LEASED':
                if self._billing(session, job) != 'RESERVED':
                    return False
                job.state = 'INTENT'; job.dispatch_intent_at = self._now(session)
                accepted = True
        return accepted

    def defer_execution(self, claim):
        """No synthetic observation for a request that was never dispatched."""
        with self._transaction() as session:
            job = self._guard(session, claim, kind=self.KIND)
            if job is not None and job.state == 'LEASED':
                state = 'CANCELED' if self._billing(session, job) in {None, 'RESERVED'} else 'RECONCILE'
                self._terminal(job, state, self._now(session))

    def execution_authorized(self, claim):
        """Fence again after the independently committed quota permission.

        This cannot unsend work or keep a lease alive; no lock leaves the method.
        A refusal retains the committed uncertain debit without fabricating an
        observation for a fixture that was never executed.
        """
        authorized = False
        with self._transaction() as session:
            job = self._guard(session, claim, kind=self.KIND)
            authorized = job is not None and job.state == 'INTENT' and self._billing(session, job) == 'UNCERTAIN'
        return authorized

    def complete_execution(self, claim, result):
        if not isinstance(claim, Claim) or not isinstance(result, StockResult):
            raise ValueError('Typed claim and validated provider result required')
        identifier = None
        with self._transaction() as session:
            initial = session.get(Job, claim.job_id)
            if (initial is None or initial.kind != self.KIND
                    or not self._matches(initial, claim, self._now(session))): return None
            stream = session.get(ObservationStream, initial.stream_id)
            owners = session.scalars(select(RealCheckBeneficiary.user_id).where(
                RealCheckBeneficiary.job_id == initial.id, RealCheckBeneficiary.generation == initial.generation)).all()
            lock_graph(session, stream.product_id, owners)
            job = self._guard(session, claim, kind=self.KIND)
            if job is None or job.state != 'INTENT': return None
            stream, product = self._stream(session, job.stream_id)
            now = self._now(session)
            debit = session.scalar(select(ProviderQuotaReservation).where(
                ProviderQuotaReservation.provider_id == stream.provider_id,
                ProviderQuotaReservation.request_id == job.request_id))
            if (debit is None or debit.state not in {'CHARGED','UNCERTAIN'}
                    or debit.dispatched_at is None or debit.dispatched_at < job.dispatch_intent_at
                    or not self._valid_debit(session,debit,stream.provider_id)):
                raise JobDenied('NO_COMMITTED_EXECUTION_DEBIT')
            result.validate_request(ProductIdentity(product.namespace, product.external_id), _context(product))
            if (result.simulated or result.provider_id != stream.provider_id or result.comparison is None
                    or result.comparison.baseline_version != stream.baseline_version
                    or not job.claimed_at <= result.check_started_at <= job.dispatch_intent_at <= result.check_completed_at <= now
                    or (result.observed_at is not None and result.observed_at < job.dispatch_intent_at)
                    or (debit.state == 'UNCERTAIN' and result.availability != Availability.UNKNOWN)):
                raise ValueError('Result does not match this committed execution')
            beneficiaries = self._beneficiaries(session, job, product.id, now)
            if not beneficiaries or job.subscription_id not in {sub.id for sub in beneficiaries}:
                self._terminal(job, 'RECONCILE', now)
                return None
            self._validate_completion(session, job, now, debit)
            row = save_observation(session, product.id, result)
            if row.stream_id != job.stream_id: raise ValueError('Observation escaped its claimed stream')
            row.real_job_id = job.id
            session.flush()
            self._record_alert_decisions(session, job, product, stream, row, beneficiaries)
            # Successful evidence and UNKNOWN both consume a scheduled attempt;
            # UNKNOWN gets at least 30 seconds, never a fabricated unavailable state.
            for sub in beneficiaries if self._advance_schedule(session,job) else ():
                interval = max(sub.check_interval_seconds, 30) if result.availability == Availability.UNKNOWN else sub.check_interval_seconds
                sub.next_check_at = next_due(now, interval)
            self._terminal(job, 'COMPLETED' if debit.state == 'CHARGED' else 'RECONCILE', now)
            session.flush(); identifier = row.id
        return identifier
