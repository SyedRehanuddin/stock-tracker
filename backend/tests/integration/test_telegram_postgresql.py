"""Real isolated PostgreSQL linking and fictional Telegram lifecycle."""
from datetime import timedelta
from uuid import uuid4
import pytest
from sqlalchemy import delete,select,update,func
from backend.tests.integration.test_email_postgresql import email_graph,observations,watch,restock,rows

pytestmark=pytest.mark.db_integration


@pytest.fixture
def telegram_graph(email_graph):
    w,a,b=email_graph
    try:yield w,a,b
    finally:
        from backend.app.database.models import TelegramBinding,TelegramLinkChallenge,NotificationOutbox
        with w.databases.application.begin() as c:
            from backend.app.database.models import NotificationDeliveryAttempt
            ids=select(NotificationOutbox.id).where(NotificationOutbox.channel=='TELEGRAM',NotificationOutbox.recipient_id.in_(w.users))
            c.execute(delete(NotificationDeliveryAttempt).where(NotificationDeliveryAttempt.outbox_id.in_(ids)))
            c.execute(delete(NotificationOutbox).where(NotificationOutbox.channel=='TELEGRAM',NotificationOutbox.recipient_id.in_(w.users)))
            c.execute(delete(TelegramBinding).where(TelegramBinding.user_id.in_(w.users)))
            c.execute(delete(TelegramLinkChallenge).where(TelegramLinkChallenge.user_id.in_(w.users)))


def start(w,who=0):
    response=w.call('post','/api/telegram/link/start',who=who,json={})
    assert response.status_code==200
    assert response.headers['cache-control']=='no-store'
    assert response.json()['status']=='AWAITING_TRUSTED_CONFIRMATION'
    return response.json()['challenge']


def source(w):
    from backend.app.telegram.proof import IsolatedTestUpdateSource
    return IsolatedTestUpdateSource(w.databases.app_target)


def link(w,who=0,number=1,**kwargs):
    from backend.app.telegram.contracts import FictionalRecipient
    adapter=source(w)
    proof=adapter.issue(account_id=w.users[who],challenge=start(w,who),
        recipient=FictionalRecipient(f'TEST_USER_{number}',f'TEST_CHAT_{number+100}'),**kwargs)
    return adapter.consume(proof)


def consent(w,enabled=True,who=0):
    response=w.call('post','/api/telegram/consent',who=who,json={'enabled':enabled})
    assert response.status_code==200
    return response.json()


def test_link_requires_trusted_test_proof_and_separate_consent(telegram_graph):
    from backend.app.database.models import TelegramLinkChallenge,TelegramBinding
    from backend.app.telegram.contracts import challenge_digest,FictionalRecipient
    w,a,b=telegram_graph;token=start(w)
    with w.databases.application.connect() as c:
        row=c.execute(select(TelegramLinkChallenge.__table__).where(TelegramLinkChallenge.user_id==w.users[0])).mappings().one()
        assert row['digest']==challenge_digest(token) and token not in str(dict(row))
    adapter=source(w);proof=adapter.issue(account_id=w.users[0],challenge=token,recipient=FictionalRecipient('TEST_USER_1','TEST_CHAT_2'))
    assert adapter.consume(proof)=='TEST_ONLY_LINKED'
    assert adapter.consume(proof)=='REJECTED'
    status=w.call('get','/api/telegram/link/status').json()
    assert status['binding']=='TEST_ONLY' and status['consented'] is False and status['externally_deliverable'] is False
    assert all(term not in str(status) for term in ('TEST_CHAT_','TEST_USER_',token,'digest','authorization_id'))
    assert consent(w)['consented'] is True
    with w.databases.application.connect() as c:
        saved=c.execute(select(TelegramBinding.__table__).where(TelegramBinding.user_id==w.users[0])).mappings().one()
        assert saved['provenance']=='TEST_ONLY' and saved['authorization_id'] is not None


@pytest.mark.parametrize('change',['expired','forwarded','group','channel','stale','future','wrong_account'])
def test_bad_matched_proof_is_terminal_and_cannot_be_replayed(telegram_graph,change):
    from datetime import UTC,datetime
    from backend.app.telegram.contracts import FictionalRecipient
    from backend.app.database.models import TelegramLinkChallenge
    w,a,b=telegram_graph;token=start(w);adapter=source(w)
    kwargs={'chat_type':change} if change in {'group','channel'} else {}
    if change=='forwarded':kwargs['forwarded']=True
    if change in {'stale','future'}:kwargs['occurred_at']=datetime.now(UTC)+timedelta(hours=-1 if change=='stale' else 1)
    if change=='expired':
        with w.databases.application.begin() as c:
            earlier=c.scalar(select(func.clock_timestamp()))-timedelta(hours=1)
            c.execute(update(TelegramLinkChallenge).where(TelegramLinkChallenge.user_id==w.users[0]).values(
                created_at=earlier,expires_at=earlier+timedelta(minutes=10),window_started_at=earlier))
    proof=adapter.issue(account_id=w.users[1] if change=='wrong_account' else w.users[0],challenge=token,
        recipient=FictionalRecipient('TEST_USER_1','TEST_CHAT_2'),**kwargs)
    assert adapter.consume(proof)=='REJECTED' and adapter.consume(proof)=='REJECTED'
    assert w.call('get','/api/telegram/link/status').json()['binding']=='NONE'


def test_one_outstanding_challenge_rate_limit_cancel_and_revocation(telegram_graph):
    from backend.app.telegram.contracts import FictionalRecipient
    w,a,b=telegram_graph;adapter=source(w);old=start(w)
    for _ in range(4):current=start(w)
    assert w.call('post','/api/telegram/link/start',json={}).status_code==429
    assert adapter.consume(adapter.issue(account_id=w.users[0],challenge=old,recipient=FictionalRecipient('TEST_USER_1','TEST_CHAT_2')))=='REJECTED'
    for _ in range(2):assert w.call('post','/api/telegram/link/revoke',json={}).status_code==200
    assert adapter.consume(adapter.issue(account_id=w.users[0],challenge=current,recipient=FictionalRecipient('TEST_USER_1','TEST_CHAT_2')))=='REJECTED'
    assert w.call('post','/api/telegram/link/start',json={}).status_code==429


def test_duplicate_chat_owner_and_replacement_never_inherits_consent(telegram_graph):
    w,a,b=telegram_graph
    assert link(w)=='TEST_ONLY_LINKED';consent(w)
    assert link(w,1)=='REJECTED'
    assert link(w,number=3)=='TEST_ONLY_LINKED'
    assert w.call('get','/api/telegram/link/status').json()['consented'] is False


def test_public_fields_and_admin_cannot_forge_or_inspect_other_binding(telegram_graph):
    from backend.app.database.models import User
    w,a,b=telegram_graph;assert link(w,1)=='TEST_ONLY_LINKED'
    with w.databases.application.begin() as c:c.execute(update(User).where(User.id==w.users[0]).values(role='ADMIN'))
    assert w.call('get','/api/telegram/link/status',params={'user_id':str(w.users[1])}).json()['binding']=='NONE'
    for payload in ({'chat_id':'TEST_CHAT_1'},{'verified':True},{'user_id':str(w.users[1])}):
        assert w.call('post','/api/telegram/link/start',json=payload).status_code==422
    assert w.call('post','/api/telegram/consent',json={'enabled':True}).status_code==409
    assert w.call('post','/api/telegram/consent',json={'enabled':'true'}).status_code==422
    assert w.call('post','/api/telegram/link/confirm',json={'verified':True}).status_code==404


def telegram_ready(w):
    from backend.app.database.models import UserSettings
    assert link(w)=='TEST_ONLY_LINKED';consent(w)
    with w.databases.application.begin() as c:
        c.execute(UserSettings.__table__.insert().values(user_id=w.users[0],telegram_enabled=True))


def tg_process(w,sink=None):
    from backend.app.telegram.processor import LocalTelegramProcessor
    from backend.app.telegram.transport import LocalTelegramSink
    return LocalTelegramProcessor(w.databases.app_target,LocalTelegramSink() if sink is None else sink).run()


def test_event_time_channel_separation_and_test_acceptance(telegram_graph):
    from backend.app.telegram.transport import LocalTelegramSink
    from backend.app.database.models import NotificationOutbox
    w,a,b=telegram_graph;telegram_ready(w);restock(w)
    saved=rows(w)
    assert len(saved)==5 and sum(r.channel=='TELEGRAM' for r in saved)==1
    sink=LocalTelegramSink();result=tg_process(w,sink)
    assert result['accepted']==1 and result['externally_delivered']==0 and len(sink.messages)==1
    assert tg_process(w,sink)['attempted']==0
    assert all(r.state=='PENDING' and r.attempt_count==0 for r in rows(w) if r.channel!='TELEGRAM')
    telegram=next(r for r in rows(w) if r.channel=='TELEGRAM')
    assert telegram.state=='TEST_ACCEPTED' and telegram.attempt_count==1 and telegram.delivered_at is None


@pytest.mark.parametrize('missing',['binding','consent','preference'])
def test_event_time_gates_and_late_link_never_backfill(telegram_graph,missing):
    from backend.app.database.models import UserSettings
    from backend.app.events.storage import record_restock
    from backend.app.database.models import StockCheckAttempt
    from sqlalchemy.orm import Session
    w,a,b=telegram_graph
    if missing!='binding':assert link(w)=='TEST_ONLY_LINKED'
    if missing=='preference':consent(w)
    if missing!='preference':
        with w.databases.application.begin() as c:c.execute(UserSettings.__table__.insert().values(user_id=w.users[0],telegram_enabled=True))
    restock(w);assert not [r for r in rows(w) if r.channel=='TELEGRAM']
    if missing=='binding':assert link(w)=='TEST_ONLY_LINKED'
    consent(w)
    with w.databases.application.begin() as c:c.execute(update(UserSettings).where(UserSettings.user_id==w.users[0]).values(telegram_enabled=True))
    with Session(w.databases.application) as s:
        attempts=s.scalars(select(StockCheckAttempt).order_by(StockCheckAttempt.mock_sequence)).all()
        assert record_restock(s,attempts[1],attempts[2]) is None;s.commit()
    assert not [r for r in rows(w) if r.channel=='TELEGRAM']


@pytest.mark.parametrize('change',['consent','revoke','replace','disabled','paused','notifications_off','preference_off','unsubscribe','stale'])
def test_current_telegram_authorization_suppresses_old_work(telegram_graph,change):
    from backend.app.database.models import User,UserSettings,NotificationOutbox
    w,a,b=telegram_graph;telegram_ready(w);restock(w)
    if change=='consent':consent(w,False);consent(w,True)
    elif change=='revoke':assert w.call('post','/api/telegram/link/revoke',json={}).status_code==200
    elif change=='replace':assert link(w,number=3)=='TEST_ONLY_LINKED';consent(w)
    elif change=='unsubscribe':
        assert w.call('delete','/api/watchlist/'+a['subscription_id']).status_code==204
        assert w.add(product='SIM-ORBIT-MOUSE').status_code==201
    else:
        with w.databases.application.begin() as c:
            if change=='disabled':c.execute(update(User).where(User.id==w.users[0]).values(status='DISABLED'))
            elif change=='stale':c.execute(update(NotificationOutbox).where(NotificationOutbox.channel=='TELEGRAM').values(created_at=func.clock_timestamp()-timedelta(days=2)))
            else:c.execute(update(UserSettings).where(UserSettings.user_id==w.users[0]).values(**{
                'paused':{'paused':True},'notifications_off':{'notifications_enabled':False},'preference_off':{'telegram_enabled':False}}[change]))
    assert tg_process(w)['attempted']==0
    saved=next(r for r in rows(w) if r.channel=='TELEGRAM')
    assert saved.state=='CANCELED' and saved.attempt_count==0 and saved.delivered_at is None


def test_direct_untrusted_proof_cannot_mutate_even_inside_test_session(telegram_graph):
    from types import SimpleNamespace
    from datetime import UTC,datetime
    from sqlalchemy.orm import Session
    from backend.app.telegram.proof import consume_in_session,TestProofError
    from backend.app.telegram.contracts import FictionalRecipient
    w,a,b=telegram_graph;token=start(w)
    forged=SimpleNamespace(account_id=w.users[0],challenge=token,recipient=FictionalRecipient('TEST_USER_1','TEST_CHAT_2'),
        occurred_at=datetime.now(UTC),update_id=uuid4(),chat_type='private',forwarded=False)
    with Session(w.databases.application) as session:
        with pytest.raises(TestProofError):consume_in_session(session,forged)
        session.rollback()


def test_telegram_snapshot_null_provenance_is_rejected_by_postgresql(telegram_graph):
    from sqlalchemy.orm import Session
    from sqlalchemy.exc import IntegrityError
    from backend.app.database.models import NotificationOutbox
    w,a,b=telegram_graph;telegram_ready(w);restock(w)
    with Session(w.databases.application) as session:
        with pytest.raises(IntegrityError):session.execute(update(NotificationOutbox).where(
            NotificationOutbox.channel=='TELEGRAM').values(telegram_provenance=None))
        session.rollback()


def test_sealed_test_proof_rejected_by_innermost_mutator_on_read_only_dev_connection(telegram_graph):
    from sqlalchemy.orm import Session
    from sqlalchemy import text
    from backend.app.observations.config import operator_target,ROOT
    from backend.app.database.session import build_engine
    from backend.app.telegram.proof import consume_in_session,TestProofError
    from backend.app.telegram.contracts import FictionalRecipient
    w,a,b=telegram_graph
    proof=source(w).issue(account_id=w.users[0],challenge=start(w),recipient=FictionalRecipient('TEST_USER_1','TEST_CHAT_2'))
    engine=build_engine(operator_target('dev',env_file=ROOT/'.env').settings)
    try:
        with engine.connect() as c:
            c.execute(text('SET TRANSACTION READ ONLY'))
            with Session(c) as session:
                with pytest.raises(TestProofError,match='authenticated isolated'):consume_in_session(session,proof)
    finally:engine.dispose()


@pytest.mark.parametrize('mode',['account','chat','user','provenance','bounds','consent'])
def test_real_binding_constraints_reject_invalid_identity_associations(telegram_graph,mode):
    from sqlalchemy.orm import Session
    from sqlalchemy.exc import IntegrityError
    from backend.app.database.models import TelegramBinding
    w,a,b=telegram_graph;assert link(w)=='TEST_ONLY_LINKED'
    original=rows(w,TelegramBinding)[0]
    data={c.name:getattr(original,c.name) for c in TelegramBinding.__table__.c}
    data.update(id=uuid4(),proof_update_id=uuid4(),telegram_user='TEST_USER_7',private_chat='TEST_CHAT_8')
    if mode!='account':data['user_id']=w.users[1]
    if mode=='chat':data['private_chat']=original.private_chat
    if mode=='user':data['telegram_user']=original.telegram_user
    if mode=='provenance':data['provenance']='REAL'
    if mode=='bounds':data['private_chat']='TEST_CHAT_4503599627370496'
    if mode=='consent':data['authorization_id']=uuid4()
    with Session(w.databases.application) as session:
        with pytest.raises(IntegrityError):session.execute(TelegramBinding.__table__.insert().values(**data))
        session.rollback()


def test_wrong_account_does_not_burn_owner_challenge_and_failed_proof_does(telegram_graph):
    from backend.app.telegram.contracts import FictionalRecipient
    from backend.app.database.models import TelegramLinkChallenge
    w,a,b=telegram_graph;token=start(w);adapter=source(w);recipient=FictionalRecipient('TEST_USER_1','TEST_CHAT_2')
    assert adapter.consume(adapter.issue(account_id=w.users[1],challenge=token,recipient=recipient))=='REJECTED'
    assert adapter.consume(adapter.issue(account_id=w.users[0],challenge=token,recipient=recipient,forwarded=True))=='REJECTED'
    assert adapter.consume(adapter.issue(account_id=w.users[0],challenge=token,recipient=recipient))=='REJECTED'
    assert next(r for r in rows(w,TelegramLinkChallenge) if r.user_id==w.users[0]).state=='FAILED'


def test_active_binding_authorization_mismatch_suppresses_work(telegram_graph):
    from backend.app.database.models import TelegramBinding
    w,a,b=telegram_graph;telegram_ready(w);restock(w)
    with w.databases.application.begin() as c:c.execute(update(TelegramBinding).where(TelegramBinding.user_id==w.users[0]).values(authorization_id=uuid4()))
    assert tg_process(w)['attempted']==0
    assert next(r for r in rows(w) if r.channel=='TELEGRAM').state=='CANCELED'


@pytest.mark.parametrize('scheduled',[False,True])
def test_telegram_fanout_failure_rolls_back_shared_observation_event_and_channels(telegram_graph,monkeypatch,scheduled):
    from backend.app.notifications import storage
    from backend.app.database.models import StockCheckAttempt,StockEvent,UserSubscription
    from backend.tests.integration.test_observation_postgresql import run
    from backend.app.observations.execution import CheckExecutionError
    from backend.app.scheduler.service import Scheduler
    from datetime import UTC,datetime
    w,a,b=telegram_graph;telegram_ready(w);run(w);run(w)
    def failed(*a,**k):raise RuntimeError('FICTIONAL_FANOUT_FAILURE')
    monkeypatch.setattr(storage,'insert_telegram_recipient',failed)
    if scheduled:
        with w.databases.application.begin() as c:c.execute(update(UserSubscription).where(UserSubscription.user_id.in_(w.users)).values(next_check_at=datetime(2020,1,1,tzinfo=UTC)))
        result=Scheduler(w.databases.app_target).cycle()
        assert result.persisted_checks==0
    else:
        with pytest.raises(CheckExecutionError):run(w)
    assert len(rows(w,StockCheckAttempt))==2 and not rows(w,StockEvent) and not rows(w)


def test_scheduled_restock_uses_same_telegram_event_time_selection(telegram_graph):
    from backend.app.database.models import UserSubscription
    from backend.app.scheduler.service import Scheduler
    from backend.tests.integration.test_observation_postgresql import run
    from datetime import UTC,datetime
    w,a,b=telegram_graph;telegram_ready(w);run(w);run(w)
    with w.databases.application.begin() as c:c.execute(update(UserSubscription).where(UserSubscription.user_id.in_(w.users)).values(next_check_at=datetime(2020,1,1,tzinfo=UTC)))
    assert Scheduler(w.databases.app_target).cycle().persisted_checks==1
    assert len(rows(w))==5 and sum(r.channel=='TELEGRAM' for r in rows(w))==1


def test_terminal_telegram_evidence_survives_unsubscribe_and_other_user_unaffected(telegram_graph):
    w,a,b=telegram_graph;telegram_ready(w);restock(w);assert tg_process(w)['accepted']==1
    assert w.call('delete','/api/watchlist/'+a['subscription_id']).status_code==204
    job=next(r for r in rows(w) if r.channel=='TELEGRAM')
    assert job.state=='TEST_ACCEPTED' and job.subscription_id is None and job.source_subscription_id is not None
    assert len(w.call('get','/api/notifications',who=1).json()['items'])==1


@pytest.mark.parametrize('failed',[False,True])
def test_local_failure_and_ambiguous_exception_are_terminal_and_sanitized(telegram_graph,monkeypatch,failed,caplog):
    from backend.app.telegram.transport import LocalTelegramSink,TestOutcome
    w,a,b=telegram_graph;telegram_ready(w);restock(w);sink=LocalTelegramSink((TestOutcome.TEST_FAILED,))
    if failed:
        def error(*a,**k):raise RuntimeError('FICTIONAL_SECRET_CHAT_VALUE')
        monkeypatch.setattr(sink,'submit',error)
    result=tg_process(w,sink)
    assert result['failed']==1 and result['externally_delivered']==0 and tg_process(w)['attempted']==0
    job=next(r for r in rows(w) if r.channel=='TELEGRAM')
    assert job.state=='FAILED' and job.attempt_count==1 and job.delivered_at is None
    assert not caplog.records
