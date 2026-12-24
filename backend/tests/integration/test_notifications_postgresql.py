"""Event-time internal outbox evidence on the isolated real PostgreSQL target."""
from dataclasses import replace
from datetime import timedelta
from uuid import UUID,uuid4
import pytest
from sqlalchemy import delete,select,update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from backend.tests.integration.test_events_postgresql import observations,watch,script,three,rows
from backend.tests.integration.test_observation_postgresql import run,ORBIT
from backend.tests.integration.test_scheduler_postgresql import cycle,PAST,NOW
from backend.app.database.models import (User,UserSubscription,UserSettings,StockEvent,StockCheckAttempt,
    NotificationOutbox,AccountStatus,SubscriptionStatus,DeliveryState,DeliveryChannel,AccountRole)

pytestmark=pytest.mark.db_integration


@pytest.mark.parametrize('change',['defaults','disabled','paused','global_pause','opt_out','email_off','telegram_on','every_check','not_due','admin'])
def test_actual_event_time_policy_and_existing_setting_defaults(observations,change):
    w,a,b=observations
    with w.databases.application.begin() as c:
        if change=='disabled':c.execute(update(User).where(User.id==w.users[0]).values(status='DISABLED'))
        elif change=='paused':c.execute(update(UserSubscription).where(UserSubscription.user_id==w.users[0]).values(status='PAUSED'))
        elif change=='not_due':c.execute(update(UserSubscription).where(UserSubscription.user_id==w.users[0]).values(next_check_at=PAST+timedelta(days=9999)))
        elif change=='admin':c.execute(update(User).where(User.id==w.users[0]).values(role='ADMIN'))
        elif change!='defaults':
            values={'global_pause':{'paused':True},'opt_out':{'notifications_enabled':False},'email_off':{'email_enabled':False},'telegram_on':{'telegram_enabled':True},'every_check':{'notification_mode':'EVERY_CHECK'}}[change]
            c.execute(UserSettings.__table__.insert().values(user_id=w.users[0],**values))
    three(w)
    saved=rows(w,NotificationOutbox)
    excluded=change in {'disabled','paused','global_pause','opt_out'}
    assert len(saved)==(1 if excluded else 2)
    assert {r.recipient_id for r in saved}==({w.users[1]} if excluded else set(w.users))
    assert all(r.channel==DeliveryChannel.INTERNAL and r.state==DeliveryState.PENDING and r.attempt_count==0 and r.delivered_at is None for r in saved)


@pytest.mark.parametrize('states,count',[('A',0),('AAA',0),('?A',0),('U?A',0),('UEA',0),('?UA',2),('UAUA',4)])
def test_only_genuine_restock_produces_internal_pending_work(observations,monkeypatch,states,count):
    w,a,b=observations;script(monkeypatch,states)
    for _ in states:run(w)
    assert len(rows(w,NotificationOutbox))==count


def test_zero_original_recipients_and_later_reprocessing_never_backfill(observations):
    from backend.app.events.storage import record_restock
    w,a,b=observations
    with w.databases.application.begin() as c:c.execute(update(UserSubscription).values(status='PAUSED'))
    saved=three(w);assert not rows(w,NotificationOutbox)
    with Session(w.databases.application) as session:
        session.execute(update(UserSubscription).values(status='ACTIVE'))
        prior=session.get(StockCheckAttempt,saved[1].id);current=session.get(StockCheckAttempt,saved[2].id)
        assert record_restock(session,prior,current) is None
        session.commit()
    assert not rows(w,NotificationOutbox)


def test_duplicate_snapshot_and_database_unique_identity_are_enforced(observations):
    from backend.app.notifications.storage import Recipient,enqueue_snapshot
    w,a,b=observations;three(w);saved=rows(w,NotificationOutbox)
    assert len(saved)==2
    event=rows(w,StockEvent)[0]
    recipients=[Recipient(r.recipient_id,r.source_subscription_id,r.product_id) for r in saved]
    with Session(w.databases.application) as session:
        assert enqueue_snapshot(session,event.id,recipients+recipients)==0
        session.commit()
    data={c.name:getattr(saved[0],c.name) for c in NotificationOutbox.__table__.c}
    data.update(id=uuid4(),event_key='FICTIONAL_DIFFERENT_KEY')
    with Session(w.databases.application) as session:
        with pytest.raises(IntegrityError) as caught:session.execute(NotificationOutbox.__table__.insert().values(**data))
        assert caught.value.orig.sqlstate=='23505';session.rollback()


@pytest.mark.parametrize('change',['recipient','product','event','source','delivered','external'])
def test_event_recipient_purpose_and_no_false_delivery_constraints(observations,change):
    w,a,b=observations;three(w);saved=rows(w,NotificationOutbox)[0]
    data={c.name:getattr(saved,c.name) for c in NotificationOutbox.__table__.c};data.update(id=uuid4(),event_key=uuid4().hex)
    if change=='recipient':data['recipient_id']=next(u for u in w.users if u!=saved.recipient_id)
    elif change=='product':data['product_id']=uuid4()
    elif change=='event':data['event_id']=uuid4()
    elif change=='source':data['source_subscription_id']=uuid4()
    elif change=='external':data['channel']='EMAIL'
    else:data.update(state='DELIVERED',attempt_count=1,last_attempted_at=saved.created_at,delivered_at=saved.created_at)
    with Session(w.databases.application) as session:
        session.execute(delete(NotificationOutbox).where(NotificationOutbox.event_id==saved.event_id))
        with pytest.raises(IntegrityError) as caught:session.execute(NotificationOutbox.__table__.insert().values(**data))
        assert caught.value.orig.sqlstate in {'23503','23514'};session.rollback()


@pytest.mark.parametrize('failure',['runtime','database'])
@pytest.mark.parametrize('mode',['manual','scheduled'])
def test_failure_on_second_recipient_rolls_back_observation_event_and_all_work(observations,monkeypatch,failure,mode):
    from backend.app.notifications import storage
    from backend.app.observations.execution import CheckExecutionError
    w,a,b=observations;run(w);run(w);original=storage.insert_recipient;count=0
    def failing(*args,**kwargs):
        nonlocal count
        count+=1
        if count==2:
            if failure=='runtime':raise RuntimeError('FICTIONAL_MIDWAY_PRIVATE')
            session,event_id,recipient=args
            return original(session,event_id,replace(recipient,user_id=uuid4()))
        return original(*args,**kwargs)
    monkeypatch.setattr(storage,'insert_recipient',failing)
    if mode=='manual':
        with pytest.raises(CheckExecutionError) as caught:run(w)
        assert 'FICTIONAL_MIDWAY_PRIVATE' not in str(caught.value)
    else:
        with w.databases.application.begin() as c:c.execute(update(UserSubscription).values(next_check_at=PAST))
        result=cycle(w)
        assert result.status=='partial' and result.persisted_checks==0 and result.failures==1
        assert all(s.next_check_at==PAST for s in rows(w,UserSubscription))
    assert len(rows(w,StockCheckAttempt))==2 and not rows(w,StockEvent) and not rows(w,NotificationOutbox)
    monkeypatch.setattr(storage,'insert_recipient',original)
    if mode=='manual':assert run(w).sequence==3
    else:assert cycle(w,NOW+timedelta(seconds=30)).persisted_checks==1
    assert len(rows(w,NotificationOutbox))==2


def test_scheduled_checks_snapshot_both_owners_and_preserve_due_atomicity(observations):
    w,a,b=observations;run(w);run(w)
    with w.databases.application.begin() as c:c.execute(update(UserSubscription).values(next_check_at=PAST))
    assert cycle(w).persisted_checks==1
    assert len(rows(w,StockEvent))==1 and len(rows(w,NotificationOutbox))==2


def test_unsubscribe_cancels_only_owners_work_preserves_history_and_readd_is_not_retroactive(observations):
    w,a,b=observations;three(w);before=rows(w,NotificationOutbox)
    assert w.call('delete','/api/watchlist/'+a['subscription_id']).status_code==204
    saved=rows(w,NotificationOutbox);assert len(saved)==2
    own=next(r for r in saved if r.recipient_id==w.users[0]);other=next(r for r in saved if r.recipient_id==w.users[1])
    assert own.state==DeliveryState.CANCELED and own.subscription_id is None
    assert own.source_subscription_id==UUID(a['subscription_id']) and other.state==DeliveryState.PENDING
    assert len(rows(w,StockEvent))==1 and len(rows(w,StockCheckAttempt))==3
    new=w.add(product=ORBIT).json();assert new['subscription_id']!=a['subscription_id']
    run(w);assert {r.id for r in rows(w,NotificationOutbox)}=={r.id for r in before}


def test_internal_inspection_is_bounded_and_rechecks_current_eligibility(observations):
    from backend.app.notifications.service import pending,counts
    w,a,b=observations;three(w)
    with Session(w.databases.application) as session:
        assert len(pending(session,limit=1))==1
        assert counts(session)['PENDING']==2
        with pytest.raises(ValueError):pending(session,limit=101)
    with w.databases.application.begin() as c:c.execute(update(User).where(User.id==w.users[0]).values(status='DISABLED'))
    with Session(w.databases.application) as session:
        work=pending(session)
        assert {r.recipient_id:r.eligible_now for r in work}=={w.users[0]:False,w.users[1]:True}
        assert all(r.channel=='INTERNAL' and not r.externally_deliverable for r in work)


@pytest.mark.parametrize('admin',[False,True])
def test_notification_api_owner_filter_has_no_admin_bypass(observations,admin):
    w,a,b=observations;three(w)
    if admin:
        with w.databases.application.begin() as c:c.execute(update(User).where(User.id==w.users[0]).values(role='ADMIN'))
    first=w.call('get','/api/notifications',params={'user_id':str(w.users[1])})
    second=w.call('get','/api/notifications',who=1)
    assert first.status_code==second.status_code==200
    own=first.json()['items'];other=second.json()['items']
    assert len(own)==len(other)==1 and own[0]['id']!=other[0]['id']
    assert own[0]['event_id']==other[0]['event_id']
    assert first.headers['cache-control']=='no-store'
    assert not any(field in first.text for field in ('email','user_id','recipient_id','subscription_id','token','label'))
    assert w.call('post','/api/notifications',json={}).status_code==405


@pytest.mark.parametrize('state',['revoked','expired','disabled'])
def test_notification_api_current_auth_state_is_required(observations,state):
    from backend.app.auth.models import AuthSession
    from sqlalchemy import func,text
    w,a,b=observations
    with w.databases.application.begin() as c:
        if state=='disabled':c.execute(update(User).where(User.id==w.users[0]).values(status='DISABLED'))
        elif state=='revoked':c.execute(update(AuthSession).where(AuthSession.user_id==w.users[0]).values(revoked_at=func.now()))
        else:c.execute(update(AuthSession).where(AuthSession.user_id==w.users[0]).values(created_at=func.now()-text("interval '2 hours'"),expires_at=func.now()-text("interval '1 hour'")))
    assert w.call('get','/api/notifications').status_code==401


@pytest.mark.parametrize('limit',['0','101','bad'])
def test_notification_api_rejects_unbounded_or_invalid_limits(observations,limit):
    w,a,b=observations
    assert w.call('get','/api/notifications?limit='+limit).status_code==422


def test_notification_api_sanitizes_storage_failure(observations,monkeypatch):
    w,a,b=observations;original=Session.execute
    def fail(session,statement,*args,**kwargs):
        if 'notification_outbox' in str(statement):raise RuntimeError('FICTIONAL_PRIVATE_OUTBOX_SQL')
        return original(session,statement,*args,**kwargs)
    monkeypatch.setattr(Session,'execute',fail)
    response=w.call('get','/api/notifications')
    assert response.status_code==503 and 'FICTIONAL_PRIVATE_OUTBOX_SQL' not in response.text
