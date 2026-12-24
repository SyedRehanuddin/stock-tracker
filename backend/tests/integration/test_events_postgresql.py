"""Restock ledger behavior on guarded isolated PostgreSQL, no deliveries."""
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4
import pytest
from sqlalchemy import delete,func,select,update
from sqlalchemy.exc import IntegrityError,ProgrammingError
from sqlalchemy.orm import Session
from backend.tests.integration.test_observation_postgresql import observations,watch,run,ORBIT
from backend.tests.integration.test_scheduler_postgresql import cycle,NOW,PAST,rows
from backend.app.database.models import Product,StockCheckAttempt,StockEvent,NotificationOutbox,UserSubscription,User,AccountRole,AccountStatus
from backend.app.auth.models import AuthSession
from backend.app.observations.execution import CheckExecutionError

pytestmark=pytest.mark.db_integration


def script(monkeypatch,states):
    from backend.app.observations import execution
    from backend.app.providers.mock import MockStep
    from backend.app.providers.models import ProductIdentity,OfferContext,Availability,ProviderError,ErrorCode
    from backend.app.watchlist.catalog import resolve
    fixture=resolve(ProductIdentity('mock',ORBIT),OfferContext())
    mapping={'U':Availability.UNAVAILABLE,'A':Availability.AVAILABLE,'?':Availability.UNKNOWN}
    steps=tuple(MockStep(error=ProviderError(ErrorCode.TEMPORARY_FAILURE,'Fictional test failure',True)) if state=='E' else MockStep(mapping[state]) for state in states)
    replacement=replace(fixture,steps=steps)
    monkeypatch.setattr(execution,'resolve',lambda identity,context:replacement if identity==fixture.identity and context==fixture.context else resolve(identity,context))


def three(w):return [run(w) for _ in range(3)]


def test_orbit_creates_one_shared_simulated_event_and_no_outbox(observations,monkeypatch):
    w,a,b=observations;saved=three(w)
    assert run(w).sequence==4
    events=rows(w,StockEvent);assert len(events)==1
    event=events[0]
    assert event.triggering_observation_id==saved[2].id and event.previous_observation_id==saved[1].id
    assert event.triggering_sequence==3 and event.previous_sequence==2 and event.simulated
    def deny(*a,**kw):raise AssertionError('Read must never execute a check')
    from backend.app.observations.execution import MockCheckExecutor
    monkeypatch.setattr(MockCheckExecutor,'check_in_session',deny)
    own=w.call('get','/api/watchlist/'+a['subscription_id']+'/events')
    other=w.call('get','/api/watchlist/'+b['subscription_id']+'/events',who=1)
    assert own.status_code==other.status_code==200 and own.json()==other.json()
    assert own.headers['cache-control']=='no-store'
    assert not any(value in str(own.json()) for value in ('email','user_id','subscription_id','label','token'))
    assert len(rows(w,NotificationOutbox))==2


@pytest.mark.parametrize('states,expected',[('A',0),('AAA',0),('?A',0),('U?A',0),('?UA',1),('AUA',1),('UAUA',2),('UEA',0)])
def test_actual_provider_scripts_follow_conservative_transition_rules(observations,monkeypatch,states,expected):
    w,a,b=observations;script(monkeypatch,states)
    for _ in states:run(w)
    assert len(rows(w,StockEvent))==expected
    assert len(rows(w,NotificationOutbox))==2*expected


def test_reprocessing_same_trigger_is_idempotent_and_database_unique_is_enforced(observations):
    from backend.app.events.storage import record_restock
    w,a,b=observations;three(w)
    with Session(w.databases.application) as session:
        checks=session.scalars(select(StockCheckAttempt).order_by(StockCheckAttempt.mock_sequence)).all()
        assert record_restock(session,checks[1],checks[2]) is None
        assert record_restock(session,checks[1],checks[2]) is None
        session.commit()
    event=rows(w,StockEvent)[0]
    data={column.name:getattr(event,column.name) for column in StockEvent.__table__.c};data['id']=uuid4()
    with Session(w.databases.application) as session:
        with pytest.raises(IntegrityError) as caught:session.execute(StockEvent.__table__.insert().values(**data));session.flush()
        assert caught.value.orig.sqlstate=='23505';session.rollback()
    assert len(rows(w,StockEvent))==1


@pytest.mark.parametrize('change',['product','trigger','previous','sequence','simulated'])
def test_postgresql_event_associations_and_origin_are_enforced(observations,change):
    w,a,b=observations;three(w)
    event=rows(w,StockEvent)[0]
    assert w.add(product='SIM-NEBULA-KEYBOARD').status_code==201
    other=next(p.id for p in rows(w,Product) if p.external_id=='SIM-NEBULA-KEYBOARD')
    data={column.name:getattr(event,column.name) for column in StockEvent.__table__.c};data['id']=uuid4()
    if change=='product':data['product_id']=other
    elif change=='trigger':data['triggering_observation_id']=uuid4()
    elif change=='previous':data['previous_observation_id']=uuid4()
    elif change=='sequence':data.update(previous_sequence=1,triggering_sequence=2)
    else:data['simulated']=False
    with Session(w.databases.application) as session:
        session.execute(delete(NotificationOutbox).where(NotificationOutbox.event_id==event.id))
        session.execute(delete(StockEvent).where(StockEvent.id==event.id))
        with pytest.raises(IntegrityError) as caught:session.execute(StockEvent.__table__.insert().values(**data));session.flush()
        assert caught.value.orig.sqlstate in {'23503','23514'}
        session.rollback()
    assert len(rows(w,StockEvent))==1


def test_event_supporting_observations_cannot_be_deleted_and_ledger_update_is_denied(observations):
    w,a,b=observations;three(w);event=rows(w,StockEvent)[0]
    with Session(w.databases.application) as session:
        with pytest.raises(IntegrityError):session.execute(delete(StockCheckAttempt).where(StockCheckAttempt.id==event.previous_observation_id));session.flush()
        session.rollback()
        with pytest.raises(ProgrammingError) as caught:session.execute(update(StockEvent).values(event_type='RESTOCK'))
        assert caught.value.orig.sqlstate=='42501';session.rollback()


def test_failure_after_event_insertion_rolls_back_check_event_and_progress(observations,monkeypatch):
    from backend.app.observations import execution
    w,a,b=observations;run(w);run(w);original=execution.record_restock
    def fail(*args):
        original(*args)
        raise RuntimeError('FICTIONAL_EVENT_PRIVATE')
    monkeypatch.setattr(execution,'record_restock',fail)
    with pytest.raises(CheckExecutionError) as caught:run(w)
    assert 'FICTIONAL_EVENT_PRIVATE' not in str(caught.value)
    assert len(rows(w,StockCheckAttempt))==2 and not rows(w,StockEvent)
    monkeypatch.setattr(execution,'record_restock',original)
    assert run(w).sequence==3 and len(rows(w,StockEvent))==1


def test_real_event_insert_fk_failure_rolls_back_new_observation(observations,monkeypatch):
    from backend.app.observations import execution
    w,a,b=observations;run(w);run(w);original=execution.record_restock
    def fail(session,previous,current):
        wrong=SimpleNamespace(**{name:getattr(current,name) for name in ('product_id','mock_sequence','availability','observed_at','error_code','simulated','provider_id')},id=uuid4())
        return original(session,previous,wrong)
    monkeypatch.setattr(execution,'record_restock',fail)
    with pytest.raises(CheckExecutionError):run(w)
    assert len(rows(w,StockCheckAttempt))==2 and not rows(w,StockEvent)


def test_scheduler_event_failure_preserves_due_and_retry_then_commits_atomically(observations,monkeypatch):
    from backend.app.observations import execution
    w,a,b=observations;run(w);run(w)
    with w.databases.application.begin() as c:c.execute(update(UserSubscription).values(next_check_at=PAST))
    original=execution.record_restock
    def fail(*args):original(*args);raise RuntimeError('FICTIONAL_EVENT_FAILURE')
    monkeypatch.setattr(execution,'record_restock',fail)
    failed=cycle(w)
    assert failed.status=='partial' and failed.persisted_checks==0
    assert len(rows(w,StockCheckAttempt))==2 and not rows(w,StockEvent)
    assert all(s.next_check_at==PAST for s in rows(w,UserSubscription))
    monkeypatch.setattr(execution,'record_restock',original)
    assert cycle(w,NOW+timedelta(seconds=30)).persisted_checks==1
    assert len(rows(w,StockEvent))==1 and len(rows(w,StockCheckAttempt))==3
    assert all(s.next_check_at>NOW for s in rows(w,UserSubscription))


@pytest.mark.parametrize('admin',[False,True])
def test_foreign_and_missing_event_history_are_uniform_even_for_admin(observations,admin):
    w,a,b=observations
    if admin:
        with w.databases.application.begin() as c:c.execute(update(User).where(User.id==w.users[0]).values(role=AccountRole.ADMIN))
    foreign=w.call('get','/api/watchlist/'+b['subscription_id']+'/events')
    missing=w.call('get','/api/watchlist/'+str(uuid4())+'/events')
    assert foreign.status_code==missing.status_code==404 and foreign.json()==missing.json()


@pytest.mark.parametrize('state',['revoked','expired','disabled'])
def test_invalid_auth_state_cannot_read_events(observations,state):
    from sqlalchemy import text
    w,a,b=observations
    with w.databases.application.begin() as c:
        if state=='disabled':c.execute(update(User).where(User.id==w.users[0]).values(status=AccountStatus.DISABLED))
        elif state=='revoked':c.execute(update(AuthSession).where(AuthSession.user_id==w.users[0]).values(revoked_at=func.now()))
        else:c.execute(update(AuthSession).where(AuthSession.user_id==w.users[0]).values(created_at=func.now()-text("interval '2 hours'"),expires_at=func.now()-text("interval '1 hour'")))
    assert w.call('get','/api/watchlist/'+a['subscription_id']+'/events').status_code==401


@pytest.mark.parametrize('query',['limit=0','limit=101','limit=bad','cursor=bad','cursor='+'a'*513])
def test_invalid_event_pagination_is_safe(observations,query):
    w,a,b=observations
    response=w.call('get','/api/watchlist/'+a['subscription_id']+'/events?'+query)
    assert response.status_code==422 and 'Traceback' not in response.text and 'SELECT' not in response.text


def test_keyset_events_survive_new_insert_and_cursor_cannot_cross_products(observations,monkeypatch):
    w,a,b=observations;script(monkeypatch,'UAUAUAUA')
    for _ in range(6):run(w)
    path='/api/watchlist/'+a['subscription_id']+'/events'
    first=w.call('get',path+'?limit=1').json()
    assert first['items'][0]['triggering_sequence']==6
    run(w);run(w)
    second=w.call('get',path,params={'limit':1,'cursor':first['next_cursor']}).json()
    third=w.call('get',path,params={'limit':1,'cursor':second['next_cursor']}).json()
    assert [second['items'][0]['triggering_sequence'],third['items'][0]['triggering_sequence']]==[4,2]
    assert third['next_cursor'] is None
    other=w.add(product='SIM-NEBULA-KEYBOARD').json()
    assert w.call('get','/api/watchlist/'+other['subscription_id']+'/events',params={'cursor':first['next_cursor']}).status_code==422


def test_deleted_subscription_loses_access_but_shared_event_survives(observations):
    w,a,b=observations;three(w)
    assert w.call('delete','/api/watchlist/'+a['subscription_id']).status_code==204
    assert w.call('get','/api/watchlist/'+a['subscription_id']+'/events').status_code==404
    assert w.call('get','/api/watchlist/'+b['subscription_id']+'/events',who=1).json()['items'][0]['triggering_sequence']==3


def test_unavailable_event_database_is_sanitized(observations,monkeypatch):
    w,a,b=observations;original=Session.scalars
    def fail(session,statement,*args,**kwargs):
        if 'stock_events' in str(statement):raise RuntimeError('FICTIONAL_PRIVATE_SQL')
        return original(session,statement,*args,**kwargs)
    monkeypatch.setattr(Session,'scalars',fail)
    response=w.call('get','/api/watchlist/'+a['subscription_id']+'/events')
    assert response.status_code==503 and 'FICTIONAL_PRIVATE_SQL' not in response.text
