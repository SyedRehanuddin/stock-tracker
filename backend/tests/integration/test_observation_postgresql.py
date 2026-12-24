"""Durable checks and private shared history on the guarded test DB only."""
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from uuid import uuid4
import os,subprocess,sys
import pytest
from sqlalchemy import delete,event,func,select,text,update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from backend.tests.integration.test_watchlist_postgresql import watch
from backend.app.database.models import Product,UserSubscription,StockCheckAttempt,StockEvent,NotificationOutbox,User,AccountRole,AccountStatus
from backend.app.auth.models import AuthSession
from backend.app.providers.models import ProductIdentity,OfferContext,Availability,ErrorCode

pytestmark=pytest.mark.db_integration
ORBIT='SIM-ORBIT-MOUSE'


@pytest.fixture
def observations(watch):
    with watch.databases.application.connect() as c:before=set(c.scalars(select(Product.id)))
    a=watch.add(product=ORBIT).json();b=watch.add(who=1,product=ORBIT).json()
    try:yield watch,a,b
    finally:
        with watch.databases.application.begin() as c:
            from backend.app.database.migrations import assert_identity
            assert_identity(c,watch.databases.app_target)
            owned_products=select(Product.id).where(Product.id.not_in(before),Product.namespace=='mock',Product.external_id.in_([ORBIT,'SIM-NEBULA-KEYBOARD','SIM-COMET-BEACON']))
            c.execute(delete(NotificationOutbox).where(NotificationOutbox.product_id.in_(owned_products)))
            c.execute(delete(StockEvent).where(StockEvent.product_id.in_(owned_products)))
            c.execute(delete(StockCheckAttempt).where(StockCheckAttempt.product_id.in_(owned_products)))


def run(watch,product=ORBIT):
    from backend.app.observations.execution import MockCheckExecutor
    return MockCheckExecutor(watch.databases.app_target).check(ProductIdentity('mock',product),OfferContext())


def test_persistence_shared_latest_history_and_exact_optional_price(observations):
    w,a,b=observations
    saved=[run(w) for _ in range(4)]
    assert [x.sequence for x in saved]==[1,2,3,4]
    assert [x.availability for x in saved]==[Availability.UNAVAILABLE]*2+[Availability.AVAILABLE]*2
    assert saved[0].price is None and saved[2].price.amount==Decimal('12.50') and saved[2].price.currency=='SIM'
    assert all(x.simulated and x.observed_at is not None for x in saved)
    for who,entry in enumerate((a,b)):
        base='/api/watchlist/'+entry['subscription_id']
        latest=w.call('get',base+'/latest-check',who=who)
        assert latest.status_code==200 and latest.json()['check']['sequence']==4
        history=w.call('get',base+'/history',who=who).json()
        assert [x['sequence'] for x in history['items']]==[4,3,2,1]
        assert history['next_cursor'] is None
        assert 'label' not in str(history) and 'user_id' not in str(history)
    with Session(w.databases.application) as s:
        assert s.scalar(select(func.count()).select_from(NotificationOutbox))==2
        rows=s.scalars(select(StockCheckAttempt).order_by(StockCheckAttempt.mock_sequence)).all()
        assert len(rows)==4 and rows[2].price_amount==Decimal('12.50')
        assert rows[0].observed_at.utcoffset().total_seconds()==0


def test_empty_reads_do_not_execute_provider(observations,monkeypatch):
    from backend.app.observations import mock
    w,a,b=observations
    def deny(*a,**kw):raise AssertionError('GET must not run a check')
    monkeypatch.setattr(mock,'execute_fixture',deny)
    base='/api/watchlist/'+a['subscription_id']
    assert w.call('get',base+'/latest-check').json()=={'check':None}
    assert w.call('get',base+'/history').json()=={'items':[],'next_cursor':None}


def test_provider_error_and_explicit_unknown_are_not_unavailable(observations):
    w,a,b=observations
    assert w.add(product='SIM-NEBULA-KEYBOARD').status_code==201
    assert w.add(product='SIM-COMET-BEACON').status_code==201
    assert run(w,'SIM-NEBULA-KEYBOARD').availability==Availability.AVAILABLE
    failure=run(w,'SIM-NEBULA-KEYBOARD')
    unknown=run(w,'SIM-COMET-BEACON')
    assert failure.availability==unknown.availability==Availability.UNKNOWN
    assert failure.error.code==ErrorCode.TEMPORARY_FAILURE and failure.observed_at is None
    assert unknown.error.code==ErrorCode.UNKNOWN_AVAILABILITY
    assert failure.price is None and unknown.price is None
    assert run(w,'SIM-NEBULA-KEYBOARD').availability==Availability.AVAILABLE
    assert run(w).sequence==1


def test_concurrent_checks_are_serialized_without_duplicate_progress(observations):
    w,a,b=observations
    with ThreadPoolExecutor(max_workers=6) as pool:results=list(pool.map(lambda _:run(w),range(6)))
    results.sort(key=lambda x:x.sequence)
    assert [x.sequence for x in results]==list(range(1,7))
    assert [x.availability for x in results]==[Availability.UNAVAILABLE]*2+[Availability.AVAILABLE]*4
    assert len({x.id for x in results})==6


def test_fresh_operator_processes_continue_committed_progress(observations):
    w,a,b=observations
    environment=os.environ.copy()
    environment['TEST_DATABASE_URL']=w.databases.app_target.settings.url.render_as_string(hide_password=False)
    states=[]
    for _ in range(3):
        result=subprocess.run([sys.executable,'-m','backend.app.observations.check','--target','test','--product-id',ORBIT],
            env=environment,capture_output=True,text=True,timeout=30)
        assert result.returncode==0,'Operator subprocess failed; private output withheld.'
        from backend.app.observations.schemas import Observation
        saved=Observation.model_validate_json(result.stdout)
        states.append(saved.availability)
    assert states==[Availability.UNAVAILABLE,Availability.UNAVAILABLE,Availability.AVAILABLE]
    assert run(w).sequence==4


def test_keyset_pagination_stays_stable_when_new_check_is_inserted(observations):
    w,a,b=observations
    for _ in range(5):run(w)
    base='/api/watchlist/'+a['subscription_id']+'/history'
    first=w.call('get',base+'?limit=2').json()
    assert [x['sequence'] for x in first['items']]==[5,4]
    run(w)
    second=w.call('get',base,params={'limit':2,'cursor':first['next_cursor']}).json()
    third=w.call('get',base,params={'limit':2,'cursor':second['next_cursor']}).json()
    assert [x['sequence'] for x in second['items']]==[3,2]
    assert [x['sequence'] for x in third['items']]==[1] and third['next_cursor'] is None
    assert w.call('get',base+'?limit=1').json()['items'][0]['sequence']==6


@pytest.mark.parametrize('query',['limit=0','limit=101','limit=bad','cursor=bad','cursor='+'a'*513])
def test_history_parameters_are_bounded_and_safe(observations,query):
    w,a,b=observations
    response=w.call('get','/api/watchlist/'+a['subscription_id']+'/history?'+query)
    assert response.status_code==422
    assert 'Traceback' not in response.text and 'SELECT' not in response.text


@pytest.mark.parametrize('admin',[False,True])
@pytest.mark.parametrize('suffix',['latest-check','history'])
def test_foreign_and_missing_subscription_reads_are_identical(observations,admin,suffix):
    w,a,b=observations
    if admin:
        with w.databases.application.begin() as c:c.execute(update(User).where(User.id==w.users[0]).values(role=AccountRole.ADMIN))
    foreign=w.call('get','/api/watchlist/'+b['subscription_id']+'/'+suffix)
    missing=w.call('get','/api/watchlist/'+str(uuid4())+'/'+suffix)
    assert foreign.status_code==missing.status_code==404 and foreign.json()==missing.json()


@pytest.mark.parametrize('state',['revoked','expired','disabled'])
def test_auth_state_rejects_both_observation_reads(observations,state):
    w,a,b=observations
    with w.databases.application.begin() as c:
        if state=='disabled':c.execute(update(User).where(User.id==w.users[0]).values(status=AccountStatus.DISABLED))
        elif state=='revoked':c.execute(update(AuthSession).where(AuthSession.user_id==w.users[0]).values(revoked_at=func.now()))
        else:c.execute(update(AuthSession).where(AuthSession.user_id==w.users[0]).values(created_at=func.now()-text("interval '2 hours'"),expires_at=func.now()-text("interval '1 hour'")))
    for suffix in ('latest-check','history'):assert w.call('get','/api/watchlist/'+a['subscription_id']+'/'+suffix).status_code==401


def test_failed_persistence_rolls_back_and_does_not_consume_step(observations):
    from backend.app.observations.execution import CheckExecutionError
    w,a,b=observations
    def fail(session,context,instances):
        if any(isinstance(obj,StockCheckAttempt) for obj in session.new):raise RuntimeError('FICTIONAL_DB_SECRET')
    event.listen(Session,'before_flush',fail)
    try:
        with pytest.raises(CheckExecutionError) as caught:run(w)
        assert 'FICTIONAL_DB_SECRET' not in str(caught.value)
    finally:event.remove(Session,'before_flush',fail)
    saved=run(w)
    assert saved.sequence==1 and saved.availability==Availability.UNAVAILABLE


def test_provider_exception_is_saved_without_raw_error(observations,monkeypatch):
    from backend.app.providers.mock import MockStockProvider
    w,a,b=observations
    def fail(*a,**kw):raise RuntimeError('FICTIONAL_PROVIDER_SECRET')
    monkeypatch.setattr(MockStockProvider,'check',fail)
    saved=run(w)
    assert saved.availability==Availability.UNKNOWN and saved.error.code==ErrorCode.TEMPORARY_FAILURE
    with Session(w.databases.application) as s:
        row=s.get(StockCheckAttempt,saved.id)
        assert 'FICTIONAL_PROVIDER_SECRET' not in row.error_details and row.observed_at is None


@pytest.mark.parametrize('product',['SIM-UNSUPPORTED','https://example.invalid/attack'])
def test_operator_rejects_unknown_products_and_urls(observations,product):
    from backend.app.observations.execution import CheckExecutionError
    w,a,b=observations
    with pytest.raises(CheckExecutionError):run(w,product)


def test_untracked_product_and_unsequenced_history_are_refused(observations):
    from backend.app.observations.execution import CheckExecutionError
    w,a,b=observations
    with pytest.raises(CheckExecutionError):run(w,'SIM-COMET-BEACON')
    first=run(w)
    with w.databases.application.begin() as c:c.execute(update(StockCheckAttempt).where(StockCheckAttempt.id==first.id).values(mock_sequence=None))
    with pytest.raises(CheckExecutionError):run(w)


@pytest.mark.parametrize('changes',[{'mock_sequence':0},{'price_amount':Decimal('-1'),'price_currency':'SIM'},
    {'price_amount':Decimal('NaN'),'price_currency':'SIM'}, {'price_amount':Decimal('Infinity'),'price_currency':'SIM'},
    {'price_amount':Decimal('1'),'price_currency':None},{'price_amount':Decimal('1'),'price_currency':'bad'}])
def test_postgresql_sequence_price_checks_are_enforced(observations,changes):
    w,a,b=observations;first=run(w)
    with Session(w.databases.application) as s:
        with pytest.raises(IntegrityError):s.execute(update(StockCheckAttempt).where(StockCheckAttempt.id==first.id).values(**changes));s.flush()
        s.rollback()


def test_duplicate_sequence_is_rejected_by_unique_index(observations):
    w,a,b=observations;one=run(w);two=run(w)
    with Session(w.databases.application) as s:
        with pytest.raises(IntegrityError):s.execute(update(StockCheckAttempt).where(StockCheckAttempt.id==two.id).values(mock_sequence=one.sequence));s.flush()
        s.rollback()


def test_deleted_subscription_is_not_a_history_access_path(observations):
    w,a,b=observations;run(w)
    assert w.call('delete','/api/watchlist/'+a['subscription_id']).status_code==204
    assert w.call('get','/api/watchlist/'+a['subscription_id']+'/history').status_code==404
    assert w.call('get','/api/watchlist/'+b['subscription_id']+'/history',who=1).status_code==200


def test_cursor_is_product_scoped_and_legacy_null_rows_paginate(observations):
    w,a,b=observations
    first=run(w);second=run(w);third=run(w)
    base='/api/watchlist/'+a['subscription_id']+'/history'
    cursor=w.call('get',base+'?limit=1').json()['next_cursor']
    assert w.add(product='SIM-NEBULA-KEYBOARD').status_code==201
    other=next(x for x in w.call('get','/api/watchlist').json()['items'] if x['product']['product_id']=='SIM-NEBULA-KEYBOARD')
    assert w.call('get','/api/watchlist/'+other['subscription_id']+'/history',params={'cursor':cursor}).status_code==422
    with w.databases.application.begin() as c:
        # This fixture intentionally converts checks to pre-Day8 legacy data.
        event_id=select(StockEvent.id).where(StockEvent.triggering_observation_id==third.id)
        c.execute(delete(NotificationOutbox).where(NotificationOutbox.event_id.in_(event_id)))
        c.execute(delete(StockEvent).where(StockEvent.triggering_observation_id==third.id))
        c.execute(update(StockCheckAttempt).where(StockCheckAttempt.id.in_([first.id,second.id])).values(mock_sequence=None,check_started_at=first.check_started_at))
    page=w.call('get',base+'?limit=1').json()
    middle=w.call('get',base,params={'limit':1,'cursor':page['next_cursor']}).json()
    tail=w.call('get',base,params={'limit':1,'cursor':middle['next_cursor']}).json()
    assert page['items'][0]['sequence']==3 and page['items'][0]['id']==str(third.id)
    assert middle['items'][0]['sequence'] is None and tail['items'][0]['sequence'] is None
    assert [middle['items'][0]['id'],tail['items'][0]['id']]==[str(x) for x in sorted([first.id,second.id],reverse=True)]
    assert tail['next_cursor'] is None


def test_unavailable_database_read_is_sanitized(observations,monkeypatch):
    w,a,b=observations
    original=Session.scalars
    def fail(session,statement,*args,**kw):
        if 'stock_check_attempts' in str(statement):raise RuntimeError('FICTIONAL_SQL_SECRET')
        return original(session,statement,*args,**kw)
    monkeypatch.setattr(Session,'scalars',fail)
    response=w.call('get','/api/watchlist/'+a['subscription_id']+'/history')
    assert response.status_code==503 and 'FICTIONAL_SQL_SECRET' not in response.text


def test_history_reads_use_fixed_joined_queries_and_no_outbox(observations):
    from backend.app.observations.service import ObservationReader
    from backend.app.auth.service import AuthService
    w,a,b=observations
    for _ in range(4):run(w)
    reader=ObservationReader(AuthService(lambda:w.databases.application,lambda:None))
    statements=[]
    def capture(conn,cursor,statement,parameters,context,executemany):statements.append(statement)
    event.listen(w.databases.application,'before_cursor_execute',capture)
    try:page=reader.history(w.tokens[0],a['subscription_id'],limit=3)
    finally:event.remove(w.databases.application,'before_cursor_execute',capture)
    assert len(page.items)==3
    assert len([s for s in statements if s.lstrip().upper().startswith('SELECT')])==3
    with Session(w.databases.application) as s:assert s.scalar(select(func.count()).select_from(NotificationOutbox))==2


def test_independent_operator_processes_serialize_same_product(observations):
    w,a,b=observations
    environment=os.environ.copy()
    environment['TEST_DATABASE_URL']=w.databases.app_target.settings.url.render_as_string(hide_password=False)
    processes=[subprocess.Popen([sys.executable,'-m','backend.app.observations.check','--target','test','--product-id',ORBIT],
        env=environment,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True) for _ in range(3)]
    from backend.app.observations.schemas import Observation
    results=[]
    try:
        for process in processes:
            output,error=process.communicate(timeout=30)
            assert process.returncode==0,'Concurrent operator failed; private output withheld.'
            results.append(Observation.model_validate_json(output))
    finally:
        for process in processes:
            if process.poll() is None:process.kill();process.wait(timeout=5)
    results.sort(key=lambda x:x.sequence)
    assert [x.sequence for x in results]==[1,2,3]
    assert [x.availability for x in results]==[Availability.UNAVAILABLE,Availability.UNAVAILABLE,Availability.AVAILABLE]


def test_unsubscribe_and_resubscribe_preserves_shared_progress(observations):
    from backend.app.observations.execution import CheckExecutionError
    w,a,b=observations
    run(w)
    assert w.call('delete','/api/watchlist/'+a['subscription_id']).status_code==204
    assert w.call('delete','/api/watchlist/'+b['subscription_id'],who=1).status_code==204
    with pytest.raises(CheckExecutionError):run(w)
    assert w.add(product=ORBIT).status_code==201
    assert run(w).sequence==2
