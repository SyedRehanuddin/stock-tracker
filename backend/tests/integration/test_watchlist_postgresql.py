"""Real two-user watchlists and concurrency, only in the isolated test database."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass,field
from datetime import UTC,datetime,timedelta
from uuid import uuid4
import secrets

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import delete,event,func,select,text,update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from backend.app.database import migrations as m
from backend.app.database.models import (User,Product,UserSubscription,AccountRole,
    AccountStatus,NotificationOutbox,StockCheckAttempt,UserSettings)
from backend.app.auth.models import AuthSession,PasswordCredential
from backend.app.auth.security import hash_password,token_digest

pytestmark=pytest.mark.db_integration
IDS=['SIM-COMET-BEACON','SIM-NEBULA-KEYBOARD','SIM-ORBIT-MOUSE']


@dataclass(repr=False)
class WatchHarness:
    clients: list
    users: list
    tokens: list=field(repr=False)
    app: object
    databases: object

    def headers(self,who=0):return {'Authorization':'Bearer '+self.tokens[who]}
    def add(self,who=0,product=IDS[0],**extra):
        return self.clients[who].post('/api/watchlist',headers=self.headers(who),json={'product_id':product}|extra)
    def call(self,method,path,who=0,**kw):
        return getattr(self.clients[who],method)(path,headers=self.headers(who),**kw)


@pytest.fixture
def watch(databases):
    from backend.app.main import create_app
    from backend.app.watchlist.config import WatchlistSettings
    app=create_app(database_settings=databases.app_target.settings,watchlist_settings=WatchlistSettings())
    users=[uuid4(),uuid4()];tokens=[secrets.token_urlsafe(32),secrets.token_urlsafe(32)]
    now=datetime.now(UTC)
    with databases.application.begin() as c:
        m.assert_identity(c,databases.app_target)
        initial_products=set(c.scalars(select(Product.id)).all())
        for user,token in zip(users,tokens):
            c.execute(User.__table__.insert().values(id=user,email=f'fictional-watch-{user.hex}@example.com'))
            c.execute(PasswordCredential.__table__.insert().values(user_id=user,password_hash=hash_password('Fictional watchlist password 42!')))
            c.execute(AuthSession.__table__.insert().values(id=uuid4(),user_id=user,token_digest=token_digest(token),created_at=now,expires_at=now+timedelta(hours=1)))
    with TestClient(app) as a,TestClient(app) as b:
        try:yield WatchHarness([a,b],users,tokens,app,databases)
        finally:
            with databases.application.begin() as c:
                m.assert_identity(c,databases.app_target)
                subscriptions=select(UserSubscription.id).where(UserSubscription.user_id.in_(users))
                c.execute(delete(NotificationOutbox).where((NotificationOutbox.subscription_id.in_(subscriptions)) | NotificationOutbox.recipient_id.in_(users)))
                c.execute(delete(UserSubscription).where(UserSubscription.user_id.in_(users)))
                c.execute(delete(AuthSession).where(AuthSession.user_id.in_(users)))
                c.execute(delete(PasswordCredential).where(PasswordCredential.user_id.in_(users)))
                c.execute(delete(UserSettings).where(UserSettings.user_id.in_(users)))
                c.execute(delete(User).where(User.id.in_(users)))
                # Only newly-created fixture identities with no remaining references.
                c.execute(delete(Product).where(Product.id.not_in(initial_products),Product.namespace=='mock',
                    Product.external_id.in_(IDS),~select(UserSubscription.id).where(UserSubscription.product_id==Product.id).exists(),
                    ~select(StockCheckAttempt.id).where(StockCheckAttempt.product_id==Product.id).exists()))


def test_add_list_detail_are_safe_simulated_and_do_not_check_stock(watch):
    response=watch.add(label='  My desk beacon  ')
    assert response.status_code==201
    data=response.json();sid=data['subscription_id']
    assert data['label']=='My desk beacon' and data['product']['simulated'] is True
    assert set(data)=={'subscription_id','product','label','created_at'}
    assert 'availability' not in response.text and 'price' not in response.text
    assert watch.tokens[0] not in response.text and 'user_id' not in response.text
    listed=watch.call('get','/api/watchlist')
    assert listed.status_code==200 and listed.headers['cache-control']=='no-store'
    assert listed.json()=={'items':[data],'capacity':5}
    assert watch.call('get','/api/watchlist/'+sid).json()==data
    with Session(watch.databases.application) as s:
        assert s.scalar(select(func.count()).select_from(StockCheckAttempt))==0
        assert s.scalar(select(func.count()).select_from(NotificationOutbox))==0


def test_two_users_reuse_product_but_labels_are_personal_and_clearable(watch):
    a=watch.add(label='First name').json();b=watch.add(who=1,label='Other name').json()
    path='/api/watchlist/'+a['subscription_id']
    assert watch.call('patch',path,json={'label':'  Renamed  '}).json()['label']=='Renamed'
    assert watch.call('patch',path,json={'label':None}).json()['label'] is None
    assert watch.call('get','/api/watchlist',who=1).json()['items']==[b]
    with Session(watch.databases.application) as s:
        rows=s.scalars(select(UserSubscription).where(UserSubscription.user_id.in_(watch.users))).all()
        assert len({r.product_id for r in rows})==1
        product=s.get(Product,rows[0].product_id)
        assert product.display_name=='[SIMULATED] Comet Desk Beacon'


def test_delete_is_personal_repeatable_and_preserves_shared_product(watch):
    a=watch.add().json();b=watch.add(who=1).json();path='/api/watchlist/'+a['subscription_id']
    assert watch.call('delete',path).status_code==204
    assert watch.call('delete',path).status_code==404
    assert watch.call('get','/api/watchlist').json()['items']==[]
    assert watch.call('get','/api/watchlist',who=1).json()['items']==[b]
    with Session(watch.databases.application) as s:
        product_id=s.scalar(select(UserSubscription.product_id).where(UserSubscription.user_id==watch.users[1]))
        assert s.get(Product,product_id) is not None


@pytest.mark.parametrize('admin',[False,True])
@pytest.mark.parametrize('method',['get','patch','delete'])
def test_foreign_and_missing_ids_are_indistinguishable_even_for_admin(watch,admin,method):
    other=watch.add(who=1).json();path='/api/watchlist/'+other['subscription_id']
    if admin:
        with watch.databases.application.begin() as c:c.execute(update(User).where(User.id==watch.users[0]).values(role=AccountRole.ADMIN))
    args={'json':{'label':'Intrusion'}} if method=='patch' else {}
    foreign=watch.call(method,path,**args)
    missing=watch.call(method,'/api/watchlist/'+str(uuid4()),**args)
    assert foreign.status_code==missing.status_code==404
    assert foreign.json()==missing.json()=={'detail':'Watchlist entry not found.'}
    assert watch.call('get','/api/watchlist',who=1).json()['items']==[other]
    assert watch.call('get','/api/watchlist?user_id='+str(watch.users[1])).json()['items']==[]


def test_duplicate_subscription_is_409_without_changing_label(watch):
    first=watch.add(label='Original').json()
    assert watch.add(label='Attempted replacement').status_code==409
    assert watch.call('get','/api/watchlist').json()['items']==[first]


def test_concurrent_duplicate_add_has_one_subscription(watch):
    with ThreadPoolExecutor(max_workers=2) as pool:responses=list(pool.map(lambda _:watch.add().status_code,range(2)))
    assert sorted(responses)==[201,409]
    assert len(watch.call('get','/api/watchlist').json()['items'])==1


def test_concurrent_users_share_exact_null_context_product(watch):
    with ThreadPoolExecutor(max_workers=2) as pool:responses=list(pool.map(lambda who:watch.add(who=who).status_code,range(2)))
    assert responses==[201,201]
    with Session(watch.databases.application) as s:
        assert len(set(s.scalars(select(UserSubscription.product_id).where(UserSubscription.user_id.in_(watch.users)))))==1
        assert s.scalar(select(func.count()).select_from(Product).where(Product.namespace=='mock',Product.external_id==IDS[0]))==1


@pytest.mark.parametrize('admin',[False,True])
def test_concurrent_adds_respect_capacity_without_admin_bypass(watch,admin):
    from backend.app.watchlist.config import WatchlistSettings
    watch.app.state.watchlist_settings=WatchlistSettings(2)
    if admin:
        with watch.databases.application.begin() as c:c.execute(update(User).where(User.id==watch.users[0]).values(role=AccountRole.ADMIN))
    with ThreadPoolExecutor(max_workers=3) as pool:responses=list(pool.map(lambda p:watch.add(product=p).status_code,IDS))
    assert sorted(responses)==[201,201,409]
    assert len(watch.call('get','/api/watchlist').json()['items'])==2
    with Session(watch.databases.application) as s:
        assert s.scalar(select(func.count()).select_from(Product).where(Product.external_id.in_(IDS)))==2


@pytest.mark.parametrize('payload',[{'product_id':'https://example.invalid/attack'},
    {'product_id':'SIM-UNSUPPORTED'},{'namespace':'amazon'},{'context':{'seller_id':'arbitrary'}},
    {'context':{'seller_id':''}}, {'context':{'delivery_region':'random'}},
    {'user_id':str(uuid4())},{'product_id':'SIM-ORBIT-MOUSE','url':'http://127.0.0.1/private'}])
def test_invalid_products_urls_contexts_and_ownership_are_rejected(watch,payload):
    response=watch.add(**payload)
    assert response.status_code==422
    assert watch.call('get','/api/watchlist').json()['items']==[]


@pytest.mark.parametrize('label',['','  ','x'*121,'a\nb','a\u200bb'])
def test_invalid_labels_do_not_mutate_subscription(watch,label):
    entry=watch.add(label='Keep').json();path='/api/watchlist/'+entry['subscription_id']
    response=watch.call('patch',path,json={'label':label})
    assert response.status_code==422
    assert watch.call('get',path).json()==entry


@pytest.mark.parametrize('field,value',[('user_id',str(uuid4())),('product_id','SIM-ORBIT-MOUSE'),('status','PAUSED')])
def test_patch_cannot_change_protected_fields(watch,field,value):
    entry=watch.add().json();path='/api/watchlist/'+entry['subscription_id']
    assert watch.call('patch',path,json={'label':'x',field:value}).status_code==422
    assert watch.call('get',path).json()==entry


@pytest.mark.parametrize('method',['get','patch','delete'])
def test_invalid_uuid_has_static_safe_422(watch,method):
    args={'json':{'label':'x'}} if method=='patch' else {}
    response=watch.call(method,'/api/watchlist/not-a-uuid',**args)
    assert response.status_code==422 and response.json()=={'detail':'Invalid request.'}


@pytest.mark.parametrize('state',['revoked','expired','disabled'])
def test_auth_state_is_checked_for_watchlist_mutations(watch,state):
    with watch.databases.application.begin() as c:
        if state=='disabled':c.execute(update(User).where(User.id==watch.users[0]).values(status=AccountStatus.DISABLED))
        elif state=='revoked':c.execute(update(AuthSession).where(AuthSession.user_id==watch.users[0]).values(revoked_at=func.now()))
        else:c.execute(update(AuthSession).where(AuthSession.user_id==watch.users[0]).values(created_at=func.now()-text("interval '2 hours'"),expires_at=func.now()-text("interval '1 hour'")))
    assert watch.add().status_code==401
    assert watch.call('get','/api/watchlist').status_code==401


def test_failure_after_catalog_insert_rolls_back_entire_add(watch):
    def fail(session,context,instances):
        if any(isinstance(obj,UserSubscription) for obj in session.new):raise RuntimeError('FICTIONAL_PRIVATE_DB_ERROR')
    event.listen(Session,'before_flush',fail)
    try:response=watch.add()
    finally:event.remove(Session,'before_flush',fail)
    assert response.status_code==503 and 'FICTIONAL_PRIVATE_DB_ERROR' not in response.text
    with Session(watch.databases.application) as s:
        assert s.scalar(select(func.count()).select_from(UserSubscription).where(UserSubscription.user_id==watch.users[0]))==0
        assert s.scalar(select(func.count()).select_from(Product).where(Product.external_id==IDS[0]))==0


def test_outbox_reference_prevents_unsafe_delete_without_cascade(watch):
    entry=watch.add().json();sid=entry['subscription_id']
    with watch.databases.application.begin() as c:
        c.execute(NotificationOutbox.__table__.insert().values(id=uuid4(),subscription_id=sid,event_key='SIM-WATCH-'+uuid4().hex))
    response=watch.call('delete','/api/watchlist/'+sid)
    assert response.status_code==409
    assert watch.call('get','/api/watchlist/'+sid).status_code==200


@pytest.mark.parametrize('label',['','   ','a\nb'])
def test_label_check_is_enforced_by_postgresql(watch,label):
    sid=watch.add().json()['subscription_id']
    with Session(watch.databases.application) as s:
        with pytest.raises(IntegrityError):
            s.execute(update(UserSubscription).where(UserSubscription.id==sid).values(label=label));s.flush()
        s.rollback()


def test_listing_is_stable_and_uses_one_join_instead_of_n_plus_one(watch):
    for product in IDS:assert watch.add(product=product).status_code==201
    from backend.app.auth.service import AuthService
    from backend.app.watchlist.service import WatchlistService
    from backend.app.watchlist.config import WatchlistSettings
    service=WatchlistService(AuthService(lambda:watch.databases.application,lambda:None),lambda:WatchlistSettings())
    statements=[]
    def record(conn,cursor,statement,parameters,context,executemany):statements.append(statement)
    event.listen(watch.databases.application,'before_cursor_execute',record)
    try:
        first=service.list(watch.tokens[0]);second=service.list(watch.tokens[0])
    finally:event.remove(watch.databases.application,'before_cursor_execute',record)
    assert first==second and len(first.items)==3
    assert len([sql for sql in statements if sql.lstrip().upper().startswith('SELECT')])==4


@pytest.mark.parametrize('state',['revoked','expired','disabled'])
def test_auth_is_rechecked_after_waiting_for_concurrent_user_lock(watch,state):
    from threading import Event
    from sqlalchemy.engine import Engine
    reached=Event()
    def before_execute(conn,cursor,statement,parameters,context,executemany):
        if 'FOR UPDATE' in statement and 'stocktracker.users' in statement:reached.set()
    with watch.databases.application.connect() as blocker:
        transaction=blocker.begin()
        blocker.execute(select(User.id).where(User.id==watch.users[0]).with_for_update())
        event.listen(Engine,'before_cursor_execute',before_execute)
        with ThreadPoolExecutor(max_workers=1) as pool:
            future=pool.submit(watch.add)
            try:
                assert reached.wait(10), 'Mutation did not reach user lock in time'
                if state=='disabled':
                    blocker.execute(update(User).where(User.id==watch.users[0]).values(status=AccountStatus.DISABLED))
                    transaction.commit()
                else:
                    with watch.databases.application.begin() as c:
                        values={'revoked_at':func.now()} if state=='revoked' else {
                            'created_at':func.now()-text("interval '2 hours'"),
                            'expires_at':func.now()-text("interval '1 hour'")}
                        c.execute(update(AuthSession).where(AuthSession.user_id==watch.users[0]).values(**values))
            finally:
                if transaction.is_active:transaction.rollback()
                event.remove(Engine,'before_cursor_execute',before_execute)
            assert future.result(timeout=15).status_code==401
    with Session(watch.databases.application) as s:
        assert s.scalar(select(func.count()).select_from(UserSubscription).where(UserSubscription.user_id==watch.users[0]))==0


def test_new_label_constraint_drift_is_detected_and_rolled_back(databases):
    with databases.migration.connect() as c:
        transaction=c.begin()
        try:
            m.assert_identity(c,databases.migration_target)
            c.execute(text('ALTER TABLE stocktracker.user_subscriptions DROP CONSTRAINT ck_user_subscriptions_label'))
            with pytest.raises(m.MigrationSafetyError):m.verify_schema(c)
        finally:transaction.rollback()
    with databases.application.connect() as c:
        m.assert_identity(c,databases.app_target)
        assert m.verify_schema(c)['revision']=='20261224_0034'
