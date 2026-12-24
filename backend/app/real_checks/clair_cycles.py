"""Fixture-only finite cycles; no live worker, standing consent or native wire.

Every cycle requires a fresh operator authorization and the owner's existing
authenticated consent. PAUSED and its due time never change. A production
recurring policy/standing grant is deliberately not provided by this class.
"""
from datetime import timedelta
from sqlalchemy import func, select
from ..database.models import User, UserSettings, UserSubscription
from ..quotas.controls import ProviderExecutionControl as Control
from ..quotas.service import QuotaDenied
from .domain import MAX_GENERATION
from .models import RealCheckJob as Job
from .one_shot import authorize_one_shot, claim_in_session
from .one_shot_models import ClairOneShotAuthorization as Authorization
from .provider_execution import ProviderChecks, ClairProviderExecutor
from .service import JobDenied


class OfflineClairCycles:
    def __init__(self, target):
        if target.name != 'test':
            raise ValueError('Clair recurring simulation requires the guarded test target')
        self.target = target

    def admit(self, operator_target, approval):
        if operator_target.name != 'test' or operator_target.purpose != 'migration':
            raise ValueError('Guarded test operator required')
        if (operator_target.database != self.target.database or operator_target.settings.url.host != self.target.settings.url.host):
            raise ValueError('Matching guarded test targets required')
        # Check predecessor, cooldown and authorization atomically under existing
        # coordination locks. No reset of terminal/uncertain work.
        return authorize_one_shot(operator_target, approval, _recurring_cycle=True)

    def claim(self):
        with ProviderChecks(self.target) as jobs, jobs._transaction() as session:
            # Reuse the scheduler's durable owner turn and due ordering. No HTTP
            # or quota operation occurs while this short transaction is held.
            candidates = session.execute(select(Job, User).join(Authorization, Authorization.job_id == Job.id)
                .join(User, User.id == Authorization.owner_id)
                .join(UserSubscription, UserSubscription.id == Authorization.subscription_id)
                .outerjoin(UserSettings, UserSettings.user_id == User.id)
                .join(Control, Control.provider_id == 'clair')
                .where(Job.state == 'READY', Job.kind == 'PROVIDER_EXECUTION', Job.source_origin == 'OFFLINE_FIXTURE',
                    Authorization.consented_at.is_not(None), Authorization.expires_at >= jobs._now(session) + timedelta(seconds=90),
                    User.status == 'ACTIVE', UserSubscription.status == 'PAUSED', UserSubscription.user_id == User.id,
                    UserSubscription.updated_at == Authorization.subscription_updated_at,
                    UserSettings.updated_at.is_not_distinct_from(Authorization.settings_updated_at),
                    func.coalesce(UserSettings.paused, False).is_(False),
                    Control.enabled.is_(True), Control.revision == Authorization.approval_revision,
                    Control.window_id == Authorization.window_id)
                .order_by(User.real_check_turn, Job.created_at, User.id, Job.id).limit(100)).all()
            for job, user in candidates:
                try:
                    claim = claim_in_session(jobs, session, job.id, lease_seconds=90)
                except QuotaDenied:
                    # Denial grants no claim/dispatch/debit and never resets work.
                    # A stale candidate must not hide a newer valid approval.
                    continue
                if claim is not None:
                    turn = session.scalar(select(func.coalesce(func.max(User.real_check_turn), 0)))
                    if turn >= MAX_GENERATION: raise JobDenied('JOB_COUNTER_REQUIRES_REVIEW')
                    user.real_check_turn = turn + 1
                    return claim
        return None

    async def execute_fixture(self, claim, response):
        with ClairProviderExecutor.offline_fixture(self.target, [response]) as executor:
            return await executor.run(claim)
