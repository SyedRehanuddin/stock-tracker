"""Committed scheduler behavior only on guarded fictional test data."""
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC,datetime,timedelta
import pytest
from sqlalchemy import delete,event,func,select,update
from sqlalchemy.orm import Session
from backend.tests.integration.test_observation_postgresql import observations,watch,run,ORBIT
from backend.app.database.models import User,UserSubscription,UserSettings,Product,StockCheckAttempt,NotificationOutbox,AccountStatus,SubscriptionStatus
from backend.app.observations.execution import MockCheckExecutor
from backend.app.scheduler.service import Scheduler,SchedulerFailure

pytestmark=pytest.mark.db_integration
NOW=datetime(2030,1,1,tzinfo=UTC)
PAST=datetime(2020,1,1,tzinfo=UTC)


@pytest.fixture
def scheduled(observations):
    w,a,b=observations
    with w.databases.application.begin() as c:
        c.execute(update(UserSubscription).where(UserSubscription.user_id.in_(w.users)).values(next_check_at=PAST))
    try:yield w,a,b
    finally:
        with w.databases.application.begin() as c:
            c.execute(delete(UserSettings).where(UserSettings.user_id.in_(w.users)))


def cycle(w,now=NOW,batch=50):return Scheduler(w.databases.app_target,batch_size=batch,clock=lambda:now).cycle()


def rows(w,model):
    with Session(w.databases.application) as s:return s.scalars(select(model)).all()


def test_shared_check_advances_both_due_subscriptions_atomically(scheduled):
    w,a,b=scheduled;result=cycle(w)
    assert result.status=='complete' and result.persisted_checks==1 and result.distinct_products_processed==1
    assert result.due_subscriptions_considered==2 and result.deferred_subscriptions==0
    assert {r.next_check_at for r in rows(w,UserSubscription)}=={NOW+timedelta(seconds=900)}
    assert sorted(u.scheduler_turn for u in rows(w,User))==[0,1]
    assert len(rows(w,StockCheckAttempt))==1 and not rows(w,NotificationOutbox)
    assert w.call('get','/api/watchlist/'+a['subscription_id']+'/latest-check').json()['check']['sequence']==1
    assert w.call('get','/api/watchlist/'+b['subscription_id']+'/history').status_code==404
    assert cycle(w).status=='idle'
    assert cycle(w,NOW+timedelta(seconds=900)).persisted_checks==1
    assert [r.mock_sequence for r in sorted(rows(w,StockCheckAttempt),key=lambda r:r.mock_sequence)]==[1,2]


@pytest.mark.parametrize('state',['subscription_paused','user_disabled','settings_paused','future'])
def test_ineligible_work_does_not_generate_checks_or_advance_due(scheduled,state):
    w,a,b=scheduled
    with w.databases.application.begin() as c:
        if state=='subscription_paused':c.execute(update(UserSubscription).values(status=SubscriptionStatus.PAUSED))
        elif state=='user_disabled':c.execute(update(User).values(status=AccountStatus.DISABLED))
        elif state=='future':c.execute(update(UserSubscription).values(next_check_at=NOW+timedelta(hours=1)))
        else:
            for user in w.users:c.execute(UserSettings.__table__.insert().values(user_id=user,paused=True))
    assert cycle(w).status=='idle' and not rows(w,StockCheckAttempt)


def test_one_paused_owner_is_not_credited_or_rescheduled(scheduled):
    w,a,b=scheduled
    with w.databases.application.begin() as c:c.execute(update(UserSubscription).where(UserSubscription.user_id==w.users[0]).values(status=SubscriptionStatus.PAUSED))
    assert cycle(w).persisted_checks==1
    by_user={r.user_id:r for r in rows(w,UserSubscription)}
    assert by_user[w.users[0]].next_check_at==PAST
    assert by_user[w.users[1]].next_check_at==NOW+timedelta(seconds=900)


def test_explicit_subscription_interval_wins_over_settings_default(scheduled):
    w,a,b=scheduled
    with w.databases.application.begin() as c:
        for user in w.users:c.execute(UserSettings.__table__.insert().values(user_id=user,default_check_interval_seconds=7200))
        c.execute(update(UserSubscription).where(UserSubscription.user_id==w.users[0]).values(check_interval_seconds=60))
    cycle(w)
    assert {r.next_check_at for r in rows(w,UserSubscription)}=={NOW+timedelta(seconds=60),NOW+timedelta(seconds=900)}


def test_fair_turns_prevent_later_user_starvation_and_preserve_product_tail(scheduled):
    w,a,b=scheduled
    assert w.call('delete','/api/watchlist/'+a['subscription_id']).status_code==204
    for product in ('SIM-COMET-BEACON','SIM-NEBULA-KEYBOARD'):assert w.add(product=product).status_code==201
    with w.databases.application.begin() as c:
        c.execute(update(UserSubscription).where(UserSubscription.user_id==w.users[0]).values(next_check_at=PAST-timedelta(days=1),check_interval_seconds=1))
        c.execute(update(UserSubscription).where(UserSubscription.user_id==w.users[1]).values(check_interval_seconds=1))
    assert cycle(w,batch=1).persisted_checks==1
    first=rows(w,StockCheckAttempt)[0].product_id
    assert cycle(w,NOW+timedelta(seconds=2),batch=1).persisted_checks==1
    orbit=next(p.id for p in rows(w,Product) if p.external_id==ORBIT)
    assert any(r.product_id==orbit for r in rows(w,StockCheckAttempt))
    cycle(w,NOW+timedelta(seconds=4),batch=1)
    assert len({r.product_id for r in rows(w,StockCheckAttempt)})==3


def test_batch_limits_distinct_products_and_reports_backlog(scheduled):
    w,a,b=scheduled
    for product in ('SIM-COMET-BEACON','SIM-NEBULA-KEYBOARD'):assert w.add(product=product).status_code==201
    with w.databases.application.begin() as c:c.execute(update(UserSubscription).values(next_check_at=PAST))
    first=cycle(w,batch=2)
    assert first.persisted_checks==2 and first.distinct_products_processed==2 and first.deferred_subscriptions>=1
    assert cycle(w,batch=2).persisted_checks==1
    assert len(rows(w,StockCheckAttempt))==3


def test_item_failure_rolls_back_observation_and_due_then_backs_off_without_starving_other_work(scheduled,monkeypatch):
    w,a,b=scheduled
    assert w.add(product='SIM-COMET-BEACON').status_code==201
    with w.databases.application.begin() as c:c.execute(update(UserSubscription).values(next_check_at=PAST))
    original=MockCheckExecutor.check_in_session
    def fail(executor,session,identity,context):
        if identity.product_id=='SIM-COMET-BEACON':raise RuntimeError('FICTIONAL_SCHEDULER_PRIVATE')
        return original(executor,session,identity,context)
    monkeypatch.setattr(MockCheckExecutor,'check_in_session',fail)
    first=cycle(w)
    assert first.status=='partial' and first.failures==1 and first.persisted_checks==1
    comet=next(p for p in rows(w,Product) if p.external_id=='SIM-COMET-BEACON')
    assert comet.scheduler_failures==1 and comet.scheduler_retry_at==NOW+timedelta(seconds=30)
    assert cycle(w,NOW+timedelta(seconds=29)).status=='deferred'
    assert cycle(w,NOW+timedelta(seconds=30)).failures==1
    comet=next(p for p in rows(w,Product) if p.id==comet.id)
    assert comet.scheduler_failures==2 and comet.scheduler_retry_at==NOW+timedelta(seconds=90)
    monkeypatch.setattr(MockCheckExecutor,'check_in_session',original)
    assert cycle(w,NOW+timedelta(seconds=90)).unknown_outcomes==1
    comet=next(p for p in rows(w,Product) if p.id==comet.id)
    assert comet.scheduler_failures==0 and comet.scheduler_retry_at is None
    assert len(rows(w,StockCheckAttempt))==2 and not rows(w,NotificationOutbox)


def test_failure_after_executor_flush_does_not_leave_detached_observation(scheduled,monkeypatch):
    w,a,b=scheduled;original=MockCheckExecutor.check_in_session
    def fail(*args,**kwargs):
        original(*args,**kwargs)
        raise RuntimeError('FICTIONAL_AFTER_FLUSH_PRIVATE')
    monkeypatch.setattr(MockCheckExecutor,'check_in_session',fail)
    result=cycle(w)
    assert result.status=='partial' and not rows(w,StockCheckAttempt)
    assert {r.next_check_at for r in rows(w,UserSubscription)}=={PAST}
    monkeypatch.setattr(MockCheckExecutor,'check_in_session',original)
    assert cycle(w,NOW+timedelta(seconds=30)).persisted_checks==1
    assert rows(w,StockCheckAttempt)[0].mock_sequence==1


def test_concurrent_cycles_do_not_duplicate_due_opportunity(scheduled):
    w,a,b=scheduled
    with ThreadPoolExecutor(max_workers=4) as pool:results=list(pool.map(lambda _:cycle(w),range(4)))
    assert sum(r.persisted_checks for r in results)==1
    assert len(rows(w,StockCheckAttempt))==1
    assert all(r.status in {'complete','idle','busy'} for r in results)


def test_manual_and_scheduler_checks_share_sequence_without_deadlock(scheduled):
    w,a,b=scheduled
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs=[pool.submit(cycle,w),pool.submit(run,w)]
        for job in jobs:job.result(timeout=15)
    assert sorted(r.mock_sequence for r in rows(w,StockCheckAttempt))==[1,2]
    assert cycle(w).status=='idle'


@pytest.mark.parametrize('change',['delete','pause','disable','interval'])
def test_changes_between_selection_and_locks_are_revalidated(scheduled,monkeypatch,change):
    w,a,b=scheduled;original=Scheduler._lock_work
    def changed(scheduler,session,product_id,now):
        with w.databases.application.begin() as c:
            if change=='delete':c.execute(delete(UserSubscription))
            elif change=='pause':c.execute(update(UserSubscription).values(status=SubscriptionStatus.PAUSED))
            elif change=='disable':c.execute(update(User).values(status=AccountStatus.DISABLED))
            else:c.execute(update(UserSubscription).values(check_interval_seconds=60))
        return original(scheduler,session,product_id,now)
    monkeypatch.setattr(Scheduler,'_lock_work',changed)
    result=cycle(w)
    assert result.persisted_checks==int(change=='interval')
    if change=='interval':assert {r.next_check_at for r in rows(w,UserSubscription)}=={NOW+timedelta(seconds=60)}


def test_infrastructure_failure_is_static_and_does_not_write(scheduled,monkeypatch):
    from backend.app.scheduler import service
    w,a,b=scheduled
    def fail(*a,**kw):raise RuntimeError('FICTIONAL_DB_PRIVATE')
    monkeypatch.setattr(service,'build_engine',fail)
    with pytest.raises(SchedulerFailure) as caught:cycle(w)
    assert 'FICTIONAL_DB_PRIVATE' not in str(caught.value) and not rows(w,StockCheckAttempt)


def test_scheduler_rejects_forged_privileged_target_before_writes(scheduled):
    from dataclasses import replace
    w,a,b=scheduled
    with pytest.raises(SchedulerFailure):Scheduler(replace(w.databases.app_target,role='postgres')).cycle()
    assert not rows(w,StockCheckAttempt)


def test_shared_benefits_do_not_starve_an_owners_exclusive_product(scheduled):
    from uuid import uuid4
    w,a,b=scheduled;third=uuid4()
    assert w.call('delete','/api/watchlist/'+b['subscription_id'],who=1).status_code==204
    for product in ('SIM-COMET-BEACON','SIM-NEBULA-KEYBOARD'):assert w.add(product=product).status_code==201
    assert w.add(who=1,product='SIM-COMET-BEACON').status_code==201
    nebula=next(p.id for p in rows(w,Product) if p.external_id=='SIM-NEBULA-KEYBOARD')
    with w.databases.application.begin() as c:
        c.execute(User.__table__.insert().values(id=third,email='fictional-scheduler-'+third.hex+'@example.invalid'))
        c.execute(UserSubscription.__table__.insert().values(user_id=third,product_id=nebula))
        c.execute(update(UserSubscription).values(next_check_at=PAST,check_interval_seconds=1))
        c.execute(update(UserSubscription).where(UserSubscription.id==a['subscription_id']).values(next_check_at=PAST-timedelta(days=1)))
    try:
        for n in range(12):assert cycle(w,NOW+timedelta(seconds=n*2),batch=1).persisted_checks==1
        orbit=next(p.id for p in rows(w,Product) if p.external_id==ORBIT)
        assert sum(r.product_id==orbit for r in rows(w,StockCheckAttempt))>=2
    finally:
        with w.databases.application.begin() as c:
            c.execute(delete(UserSubscription).where(UserSubscription.user_id==third))
            c.execute(delete(User).where(User.id==third))


def test_cross_slot_watchlist_addition_cannot_form_product_user_lock_cycle(scheduled,monkeypatch):
    from threading import Event
    w,a,b=scheduled
    assert w.call('delete','/api/watchlist/'+b['subscription_id'],who=1).status_code==204
    assert w.add(who=1,product='SIM-NEBULA-KEYBOARD').status_code==201
    with w.databases.application.begin() as c:
        c.execute(update(UserSubscription).values(next_check_at=PAST))
        c.execute(update(UserSubscription).where(UserSubscription.user_id==w.users[0]).values(next_check_at=PAST-timedelta(days=1)))
    orbit=next(p.id for p in rows(w,Product) if p.external_id==ORBIT)
    nebula=next(p.id for p in rows(w,Product) if p.external_id=='SIM-NEBULA-KEYBOARD')
    ready=Event();original=Scheduler._lock_work;future=[]
    from backend.app.watchlist import service as watchlist_service
    original_coordinate=watchlist_service.coordinate
    def entering(session):
        ready.set()
        return original_coordinate(session)
    monkeypatch.setattr(watchlist_service,'coordinate',entering)
    with ThreadPoolExecutor(max_workers=1) as pool:
        def locked(scheduler,session,product_id,now):
            if product_id==nebula:
                future.append(pool.submit(w.add,who=1,product=ORBIT))
                assert ready.wait(timeout=5),'Concurrent API did not reach first-lock coordination.'
            return original(scheduler,session,product_id,now)
        monkeypatch.setattr(Scheduler,'_lock_work',locked)
        result=cycle(w,batch=2)
        assert result.persisted_checks==2
        assert future[0].result(timeout=10).status_code==201


def test_scheduled_unknown_and_provider_failure_preserve_classification(scheduled):
    from backend.app.providers.models import Availability,ErrorCode
    w,a,b=scheduled
    for product in ('SIM-COMET-BEACON','SIM-NEBULA-KEYBOARD'):assert w.add(product=product).status_code==201
    with w.databases.application.begin() as c:c.execute(update(UserSubscription).values(next_check_at=PAST))
    assert cycle(w).unknown_outcomes==1
    result=cycle(w,NOW+timedelta(seconds=900))
    assert result.persisted_checks==3 and result.unknown_outcomes==2 and result.failures==0
    nebula=next(p.id for p in rows(w,Product) if p.external_id=='SIM-NEBULA-KEYBOARD')
    failure=next(r for r in rows(w,StockCheckAttempt) if r.product_id==nebula and r.mock_sequence==2)
    assert failure.availability==Availability.UNKNOWN and failure.error_code==ErrorCode.TEMPORARY_FAILURE
    assert failure.price_amount is None and failure.observed_at is None and not rows(w,NotificationOutbox)


def test_unsupported_offer_context_is_not_executed(scheduled):
    w,a,b=scheduled
    with w.databases.application.begin() as c:c.execute(update(Product).values(seller_id='SIM-UNSUPPORTED-SELLER'))
    assert cycle(w).status=='idle' and not rows(w,StockCheckAttempt)
    assert all(r.next_check_at==PAST for r in rows(w,UserSubscription))


def test_root_commit_failure_cannot_leave_observation_or_scheduling_progress(scheduled,monkeypatch):
    from backend.app.scheduler import service
    w,a,b=scheduled;original=service.build_engine
    def engine(settings):
        value=original(settings)
        def deny_commit(connection):raise RuntimeError('FICTIONAL_COMMIT_PRIVATE')
        event.listen(value,'commit',deny_commit)
        return value
    monkeypatch.setattr(service,'build_engine',engine)
    with pytest.raises(SchedulerFailure):cycle(w)
    assert not rows(w,StockCheckAttempt)
    assert all(r.next_check_at==PAST for r in rows(w,UserSubscription))
    assert all(u.scheduler_turn==0 for u in rows(w,User))
    monkeypatch.setattr(service,'build_engine',original)
    assert cycle(w).persisted_checks==1
    assert rows(w,StockCheckAttempt)[0].mock_sequence==1


def test_backwards_clock_does_not_create_immediately_due_success(scheduled):
    w,a,b=scheduled
    values=iter([NOW,NOW-timedelta(days=1)])
    result=Scheduler(w.databases.app_target,clock=lambda:next(values)).cycle()
    assert result.persisted_checks==1 and result.deferred_subscriptions==0
    assert all(r.next_check_at==NOW+timedelta(seconds=900) for r in rows(w,UserSubscription))
