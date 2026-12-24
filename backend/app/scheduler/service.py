"""Bounded offline cycles; PostgreSQL owns fairness, atomic progress and recovery."""
from dataclasses import asdict,dataclass
from datetime import UTC,timedelta
from sqlalchemy import func,or_,select,text,update
from ..database.models import User,UserSettings,UserSubscription,Product,AccountStatus,SubscriptionStatus
from ..database.safety import assert_permissions
from ..database.session import build_engine,build_session_factory,session_scope
from ..observations.execution import MockCheckExecutor,validate_target
from ..providers.models import ProductIdentity,OfferContext,Availability
from ..watchlist.catalog import catalog
from .policy import priority,backoff_seconds
from ..notifications.coordination import coordinate

LOCK_KEY=8382745109


class SchedulerFailure(RuntimeError):
    """Static infrastructure boundary; no provider result was fabricated."""


@dataclass
class CycleResult:
    cycle_time: str
    status: str='idle'
    due_subscriptions_considered: int=0
    distinct_products_processed: int=0
    persisted_checks: int=0
    unknown_outcomes: int=0
    failures: int=0
    deferred_subscriptions: int=0

    def as_dict(self):return asdict(self)


class Scheduler:
    def __init__(self,target,*,batch_size=50,clock=None):
        if type(batch_size) is not int or not 1<=batch_size<=100:raise ValueError('Batch size must be 1 to 100.')
        self.target=target;self.batch_size=batch_size;self.clock=clock

    def _now(self,connection):
        value=self.clock() if self.clock is not None else connection.scalar(select(func.clock_timestamp()))
        if value.utcoffset() is None:raise SchedulerFailure('Trusted scheduling clock is invalid.')
        return value.astimezone(UTC)

    @staticmethod
    def _eligible(now):
        return (User.status==AccountStatus.ACTIVE,UserSubscription.status==SubscriptionStatus.ACTIVE,
            UserSubscription.next_check_at<=now,UserSubscription.check_interval_seconds>0,
            func.coalesce(UserSettings.paused,False).is_(False))

    @staticmethod
    def _subscriptions(now,product_id=None):
        statement=select(UserSubscription.id).join(User,User.id==UserSubscription.user_id).outerjoin(UserSettings,UserSettings.user_id==User.id).where(*Scheduler._eligible(now))
        if product_id is not None:statement=statement.where(UserSubscription.product_id==product_id)
        return statement

    @staticmethod
    def _supported():
        # Public catalog is still exactly the existing three all-null-context fixtures.
        return (Product.namespace=='mock',Product.simulated.is_(True),
            Product.external_id.in_([item.product_id for item in catalog()]),
            Product.seller_id.is_(None),Product.delivery_region.is_(None),Product.condition.is_(None))

    def _candidates(self,now,*,exclude=(),cooldown=True):
        statement=select(UserSubscription.product_id).join(User,User.id==UserSubscription.user_id).join(Product,Product.id==UserSubscription.product_id).outerjoin(UserSettings,UserSettings.user_id==User.id).where(*self._eligible(now),*self._supported())
        if exclude:statement=statement.where(Product.id.not_in(exclude))
        if cooldown:statement=statement.where(or_(Product.scheduler_retry_at.is_(None),Product.scheduler_retry_at<=now))
        return statement

    def _lock_work(self,session,product_id,now):
        coordinate(session)
        # Stream locks in bounded chunks: large shared ownership does not allocate an unbounded list.
        owners=select(UserSubscription.user_id).where(UserSubscription.product_id==product_id)
        for _ in session.scalars(select(User.id).where(User.id.in_(owners)).order_by(User.id).with_for_update().execution_options(yield_per=100)):pass
        for _ in session.scalars(select(UserSettings.user_id).where(UserSettings.user_id.in_(owners)).order_by(UserSettings.user_id).with_for_update().execution_options(yield_per=100)):pass
        product=session.scalar(select(Product).where(Product.id==product_id).with_for_update(key_share=True).execution_options(populate_existing=True))
        for _ in session.scalars(select(UserSubscription.id).where(UserSubscription.id.in_(self._subscriptions(now,product_id))).order_by(UserSubscription.id).with_for_update().execution_options(yield_per=100)):pass
        # Fresh query after locks handles pause/delete/disable/interval changes while waiting.
        valid=session.scalar(self._candidates(now).where(Product.id==product_id).limit(1))
        return product if valid is not None else None

    @staticmethod
    def _credit(session,sponsor,turn):
        # A shared benefit advances due times, but consumes only its sponsor's fair turn.
        session.execute(update(User).where(User.id==sponsor).values(scheduler_turn=turn).execution_options(synchronize_session=False))

    def cycle(self):
        engine=None
        try:
            validate_target(self.target)
            engine=build_engine(self.target.settings)
            with engine.begin() as connection:
                assert_permissions(connection,self.target)
                connection.execute(text("SET LOCAL lock_timeout = '2s'"))
                connection.execute(text("SET LOCAL statement_timeout = '10s'"))
                now=self._now(connection);result=CycleResult(now.isoformat())
                if not connection.scalar(select(func.pg_try_advisory_xact_lock(LOCK_KEY))):
                    result.status='busy';return result
                with session_scope(build_session_factory(connection)) as session:
                    total=lambda:session.scalar(select(func.count()).select_from(self._candidates(now,cooldown=False).subquery()))
                    result.due_subscriptions_considered=total()
                    turn=session.scalar(select(func.max(User.scheduler_turn))) or 0
                    visited=set()
                    for _ in range(self.batch_size):
                        chosen=session.scalar(self._candidates(now,exclude=visited).order_by(*priority(User.scheduler_turn,UserSubscription.next_check_at,User.id,UserSubscription.id)).limit(1))
                        if chosen is None:break
                        visited.add(chosen)
                        product=self._lock_work(session,chosen,now)
                        if product is None:continue
                        sponsor=session.scalar(select(User.id).select_from(UserSubscription).join(User,User.id==UserSubscription.user_id).where(UserSubscription.id.in_(self._subscriptions(now,chosen))).order_by(*priority(User.scheduler_turn,UserSubscription.next_check_at,User.id,UserSubscription.id)).limit(1))
                        turn+=1
                        if turn>9223372036854775807:raise SchedulerFailure('Fairness counter requires operator review.')
                        result.distinct_products_processed+=1
                        try:
                            with session.begin_nested():
                                saved=MockCheckExecutor(self.target).check_in_session(session,ProductIdentity(product.namespace,product.external_id),OfferContext(product.seller_id,product.delivery_region,product.condition))
                                completed=max(now,self._now(connection))
                                self._credit(session,sponsor,turn)
                                statement=update(UserSubscription).where(UserSubscription.id.in_(self._subscriptions(now,chosen))).values(next_check_at=completed+UserSubscription.check_interval_seconds*text("INTERVAL '1 second'"))
                                session.execute(statement.execution_options(synchronize_session=False))
                                product.scheduler_failures=0;product.scheduler_retry_at=None
                                session.flush()
                            result.persisted_checks+=1
                            result.unknown_outcomes+=int(saved.availability==Availability.UNKNOWN)
                        except Exception:
                            # Locks precede the savepoint. A rolled-back attempt cannot advance due time.
                            self._credit(session,sponsor,turn)
                            product.scheduler_failures=min(6,product.scheduler_failures+1)
                            product.scheduler_retry_at=max(now,self._now(connection))+timedelta(seconds=backoff_seconds(product.scheduler_failures))
                            session.flush();result.failures+=1
                    result.deferred_subscriptions=total()
                    result.status='partial' if result.failures else ('complete' if result.persisted_checks else ('deferred' if result.deferred_subscriptions else 'idle'))
            # Only committed counters are returned. A root failure discards the entire cycle.
            return result
        except SchedulerFailure:raise
        except Exception:
            raise SchedulerFailure('Scheduler cycle not confirmed committed; private details withheld.') from None
        finally:
            if engine is not None:
                try:engine.dispose()
                except Exception:raise SchedulerFailure('Scheduler cleanup failed; outcome requires review.') from None
