"""Short guarded claim/start/ack/recovery transactions; never runs a transport."""
from contextlib import contextmanager
from datetime import timedelta
import hmac
from uuid import uuid4
from sqlalchemy import select,func,text,tuple_
from ..database.models import User,Product,TelegramBinding,NotificationOutbox,NotificationDeliveryAttempt
from ..database.session import build_engine,build_session_factory,session_scope
from ..database.safety import assert_permissions
from ..telegram.proof import require_test_target
from ..notifications.coordination import coordinate
from .contracts import ClaimTicket,Dispatch,DeliveryFailure,Outcome,MAX_GENERATION,new_claim_token,token_digest,utc_instant,validate_lease_seconds
from .authorization import authorized,message_for
from .storage import clear_lease,finalize,cancel_work


def bounded_limit(value):
    if type(value) is not int or not 1<=value<=100:raise ValueError('Limit must be an integer from 1 to 100.')
    return value


def channel_filter(channel):
    if channel not in {'EMAIL','TELEGRAM'}:raise ValueError('Only EMAIL or TELEGRAM test work is supported.')
    return channel


class LeaseService:
    def __init__(self,target,*,clock=None,lease_seconds=30,engine_factory=build_engine):
        try:require_test_target(target)
        except Exception:raise DeliveryFailure('Only the dedicated isolated local test target is supported.') from None
        self.target=target;self.clock=clock;self.lease_seconds=validate_lease_seconds(lease_seconds)
        self.engine_factory=engine_factory;self.last_claim_stats={'considered':0,'suppressed':0,'failed':0}

    def now(self,session):
        return utc_instant(self.clock() if self.clock is not None else session.scalar(select(func.clock_timestamp())))

    @contextmanager
    def transaction(self,phase='inspect'):
        engine=None
        try:
            engine=self.engine_factory(self.target.settings)
            with engine.begin() as connection:
                connection.info['notification_delivery_phase']=phase
                if phase in {'inspect','retention'}:connection.execute(text('SET TRANSACTION READ ONLY'))
                assert_permissions(connection,self.target)
                connection.execute(text("SET LOCAL lock_timeout = '2s'"))
                connection.execute(text("SET LOCAL statement_timeout = '10s'"))
                with session_scope(build_session_factory(connection)) as session:yield session
        except DeliveryFailure:raise
        except Exception:
            raise DeliveryFailure('Local delivery transaction not confirmed; private details withheld. Inspect durable state before retry.') from None
        finally:
            if engine is not None:
                try:engine.dispose()
                except Exception:
                    raise DeliveryFailure('Local delivery cleanup uncertain; private details withheld. Inspect durable state before retry.') from None

    @staticmethod
    def snapshots(session,*conditions,limit=100):
        return session.execute(select(NotificationOutbox.id,NotificationOutbox.recipient_id,NotificationOutbox.product_id,
            NotificationOutbox.telegram_binding_id,NotificationOutbox.channel).where(
            NotificationOutbox.notification_type.in_(['RESTOCK','TARGET_PRICE']),NotificationOutbox.channel.in_(['EMAIL','TELEGRAM']),
            *conditions).order_by(NotificationOutbox.available_at,NotificationOutbox.id).limit(limit)).all()

    @staticmethod
    def locked_jobs(session,snapshots):
        if not snapshots:return []
        for model,ids in [(User,[r.recipient_id for r in snapshots]),
            (TelegramBinding,[r.telegram_binding_id for r in snapshots if r.telegram_binding_id is not None]),
            (Product,[r.product_id for r in snapshots])]:
            if ids:
                for _ in session.scalars(select(model).where(model.id.in_(ids)).order_by(model.id).with_for_update(read=True)
                    .execution_options(populate_existing=True)):pass
        originals={r.id:tuple(r) for r in snapshots}
        jobs=session.scalars(select(NotificationOutbox).where(tuple_(NotificationOutbox.id,
            NotificationOutbox.recipient_id,NotificationOutbox.product_id).in_([
            (r.id,r.recipient_id,r.product_id) for r in snapshots])).order_by(NotificationOutbox.id).with_for_update()
            .execution_options(populate_existing=True)).all()
        # Revalidate the original selected tuple after locks, including nullable binding/channel.
        return [job for job in jobs if (job.id,job.recipient_id,job.product_id,job.telegram_binding_id,job.channel)==originals[job.id]]

    @staticmethod
    def owns(job,ticket):
        return (job.id==ticket.job_id and job.lease_generation==ticket.generation and job.claim_digest is not None
            and hmac.compare_digest(job.claim_digest,token_digest(ticket.token)))

    def claim(self,channel,*,limit=20,tracking=None):
        channel_filter(channel);bounded_limit(limit);tickets=[]
        if tracking is not None and type(tracking) is not bool:raise ValueError('Explicit message family required.')
        with self.transaction('claim') as session:
            coordinate(session);now=self.now(session)
            family=[] if tracking is None else [NotificationOutbox.tracking_decision_id.is_not(None) if tracking else NotificationOutbox.tracking_decision_id.is_(None)]
            snapshots=self.snapshots(session,NotificationOutbox.channel==channel,NotificationOutbox.state.in_(['PENDING','RETRY']),
                NotificationOutbox.claim_digest.is_(None),NotificationOutbox.available_at<=now,*family,limit=limit)
            self.last_claim_stats={'considered':len(snapshots),'suppressed':0,'failed':0}
            for job in self.locked_jobs(session,snapshots):
                now=self.now(session)
                if job.claim_digest is not None or job.state not in {'PENDING','RETRY'} or job.available_at>now:continue
                if not authorized(session,job,now):
                    cancel_work(session,job,now);self.last_claim_stats['suppressed']+=1;continue
                if job.attempt_count>=(3 if channel=='EMAIL' else 1):
                    job.state='FAILED';job.terminal_reason='ATTEMPTS_EXHAUSTED';self.last_claim_stats['failed']+=1;continue
                if job.lease_generation>=MAX_GENERATION:raise DeliveryFailure('Claim generation requires operator review.')
                token=new_claim_token();job.lease_generation+=1;job.claim_digest=token_digest(token)
                job.claimed_at=now;job.lease_expires_at=now+timedelta(seconds=self.lease_seconds)
                tickets.append(ClaimTicket(job.id,job.lease_generation,token,job.lease_expires_at))
            session.flush()
        return tickets

    def begin(self,ticket):
        if type(ticket) is not ClaimTicket:raise ValueError('A private claim ticket is required.')
        dispatch=None
        with self.transaction('begin') as session:
            coordinate(session)
            jobs=self.locked_jobs(session,self.snapshots(session,NotificationOutbox.id==ticket.job_id,limit=1))
            if not jobs:return None
            job=jobs[0];now=self.now(session)
            if not self.owns(job,ticket) or job.state not in {'PENDING','RETRY'} or job.dispatch_started_at is not None:return None
            if now<job.claimed_at:return None
            if now>=job.lease_expires_at:
                clear_lease(job);session.flush();return None
            if job.available_at>now or not authorized(session,job,now):
                cancel_work(session,job,now);session.flush();return None
            try:message=message_for(session,job)
            except ValueError:
                cancel_work(session,job,now);session.flush();return None
            from .tracking_work import rate_available
            if not rate_available(session,job,now):
                clear_lease(job);job.available_at=now+timedelta(minutes=1);session.flush();return None
            job.dispatch_started_at=now;job.active_attempt_id=uuid4();job.attempt_count+=1;job.last_attempted_at=now
            session.flush();dispatch=Dispatch(ticket,job.active_attempt_id,job.channel,message)
        return dispatch

    def acknowledge(self,ticket,outcome):
        if type(ticket) is not ClaimTicket or type(outcome) is not Outcome:raise ValueError('A private ticket and classified outcome are required.')
        with self.transaction('acknowledge') as session:
            coordinate(session)
            previous=session.scalar(select(NotificationDeliveryAttempt).where(NotificationDeliveryAttempt.outbox_id==ticket.job_id,
                NotificationDeliveryAttempt.generation==ticket.generation,NotificationDeliveryAttempt.claim_digest==token_digest(ticket.token)))
            if previous is not None:
                from .contracts import next_state
                saved=Outcome(previous.outcome.removeprefix('TEST_'))
                state=next_state(previous.channel,saved,previous.attempt_number,previous.completed_at)[0]
                return {'status':'DUPLICATE' if saved==outcome else 'STALE','state':state}
            jobs=self.locked_jobs(session,self.snapshots(session,NotificationOutbox.id==ticket.job_id,limit=1))
            if not jobs:return {'status':'STALE','state':None}
            job=jobs[0];now=self.now(session)
            if not self.owns(job,ticket) or job.dispatch_started_at is None:return {'status':'STALE','state':job.state}
            if now<job.dispatch_started_at:return {'status':'STALE','state':job.state}
            if now>=job.lease_expires_at:
                return {'status':'EXPIRED','state':finalize(session,job,Outcome.AMBIGUOUS,now)}
            if not authorized(session,job,now):
                return {'status':'CANCELED','state':finalize(session,job,Outcome.AUTHORIZATION_REVOKED,now)}
            return {'status':'ACKNOWLEDGED','state':finalize(session,job,outcome,now)}

    def recover(self,*,limit=20,channel=None):
        bounded_limit(limit)
        if channel is not None:channel_filter(channel)
        result={'recovered':0,'ambiguous':0,'canceled':0}
        with self.transaction('recover') as session:
            coordinate(session);now=self.now(session)
            conditions=[NotificationOutbox.claim_digest.is_not(None),NotificationOutbox.lease_expires_at<=now]
            if channel is not None:conditions.append(NotificationOutbox.channel==channel)
            jobs=self.locked_jobs(session,self.snapshots(session,*conditions,limit=limit))
            for job in jobs:
                now=self.now(session)
                if job.claim_digest is None or job.lease_expires_at>now:continue
                if job.dispatch_started_at is not None:
                    finalize(session,job,Outcome.AMBIGUOUS,now);result['ambiguous']+=1
                elif not authorized(session,job,now):
                    cancel_work(session,job,now);result['canceled']+=1
                else:clear_lease(job);result['recovered']+=1
            session.flush()
        return result
