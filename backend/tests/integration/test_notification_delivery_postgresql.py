"""Actual durable claims, fencing and conservative recovery on isolated PostgreSQL."""
from datetime import timedelta
from dataclasses import replace
import pytest
from sqlalchemy import select,func
from backend.app.database.models import NotificationOutbox,NotificationDeliveryAttempt,EmailTestAttempt
from backend.tests.integration.test_email_postgresql import email_graph,observations,watch,rows,restock
from backend.tests.integration.test_telegram_postgresql import telegram_graph

pytestmark=pytest.mark.db_integration


def engine_service(w,clock=None,seconds=30):
    from backend.app.notification_delivery.service import LeaseService
    return LeaseService(w.databases.app_target,clock=clock,lease_seconds=seconds)


def clock_after_work(w):
    with w.databases.application.connect() as c:return [c.scalar(select(func.clock_timestamp()))+timedelta(seconds=1)]


def test_claim_begin_acknowledge_are_durable_private_and_idempotent(email_graph):
    from backend.app.notification_delivery.contracts import Outcome
    w,a,b=email_graph;restock(w);now=clock_after_work(w);service=engine_service(w,lambda:now[0])
    tickets=service.claim('EMAIL',limit=20);assert len(tickets)==2
    assert engine_service(w,lambda:now[0]).claim('EMAIL',limit=20)==[]
    assert not rows(w,NotificationDeliveryAttempt) and not rows(w,EmailTestAttempt)
    ticket=tickets[0];job=next(r for r in rows(w) if r.id==ticket.job_id)
    assert job.claim_digest!=ticket.token and len(job.claim_digest)==64 and job.attempt_count==0
    assert service.begin(replace(ticket,token='A'*43)) is None
    dispatch=service.begin(ticket);assert dispatch is not None and dispatch.channel=='EMAIL'
    assert next(r for r in rows(w) if r.id==ticket.job_id).attempt_count==1
    receipt=service.acknowledge(ticket,Outcome.ACCEPTED)
    assert receipt=={'status':'ACKNOWLEDGED','state':'TEST_ACCEPTED'}
    assert service.acknowledge(ticket,Outcome.ACCEPTED)=={'status':'DUPLICATE','state':'TEST_ACCEPTED'}
    assert service.acknowledge(ticket,Outcome.AMBIGUOUS)['status']=='STALE'
    assert len(rows(w,NotificationDeliveryAttempt))==len(rows(w,EmailTestAttempt))==1
    assert all(r.delivered_at is None for r in rows(w))


def test_expired_pre_dispatch_claim_recovery_fences_suspended_worker(email_graph):
    from backend.app.notification_delivery.contracts import Outcome
    w,a,b=email_graph;restock(w);now=clock_after_work(w);service=engine_service(w,lambda:now[0])
    old=service.claim('EMAIL',limit=20);now[0]+=timedelta(seconds=30)
    assert service.recover(limit=20)=={'recovered':2,'ambiguous':0,'canceled':0}
    new=service.claim('EMAIL',limit=20);assert len(new)==2
    assert {t.generation for t in new}=={2}
    assert service.begin(old[0]) is None
    assert service.acknowledge(old[0],Outcome.ACCEPTED)['status']=='STALE'
    assert not rows(w,NotificationDeliveryAttempt)
    assert service.begin(new[0]) is not None


def test_dispatch_started_expiry_is_terminal_ambiguity_not_reclaimable(email_graph):
    from backend.app.notification_delivery.contracts import Outcome
    w,a,b=email_graph;restock(w);now=clock_after_work(w);service=engine_service(w,lambda:now[0])
    ticket=service.claim('EMAIL',limit=1)[0];assert service.begin(ticket) is not None
    now[0]+=timedelta(seconds=30)
    assert service.recover(limit=20)=={'recovered':0,'ambiguous':1,'canceled':0}
    assert service.recover(limit=20)=={'recovered':0,'ambiguous':0,'canceled':0}
    job=next(r for r in rows(w) if r.id==ticket.job_id)
    assert job.state=='FAILED' and job.terminal_reason=='AMBIGUOUS' and job.claim_digest is None
    assert all(t.job_id!=ticket.job_id for t in service.claim('EMAIL',limit=20))
    assert service.acknowledge(ticket,Outcome.ACCEPTED)['status']=='STALE'
    assert rows(w,NotificationDeliveryAttempt)[0].outcome=='TEST_AMBIGUOUS'


def test_internal_and_legacy_work_are_not_dispatchable(email_graph):
    w,a,b=email_graph;restock(w);service=engine_service(w)
    with pytest.raises(ValueError):service.claim('INTERNAL',limit=20)
    assert len(service.claim('TELEGRAM',limit=20))==0
    assert all(r.state=='PENDING' and r.attempt_count==0 for r in rows(w) if r.channel=='INTERNAL')


@pytest.mark.parametrize('started',[False,True])
def test_unsubscribe_invalidates_claim_and_stale_ack_without_losing_evidence(email_graph,started):
    from backend.app.notification_delivery.contracts import Outcome
    w,a,b=email_graph;restock(w);now=clock_after_work(w);service=engine_service(w,lambda:now[0])
    tickets=service.claim('EMAIL',limit=20)
    own=next(r for r in rows(w) if r.channel=='EMAIL' and r.recipient_id==w.users[0])
    ticket=next(t for t in tickets if t.job_id==own.id)
    if started:assert service.begin(ticket) is not None
    assert w.call('delete','/api/watchlist/'+a['subscription_id']).status_code==204
    saved=next(r for r in rows(w) if r.id==own.id)
    assert saved.state=='CANCELED' and saved.subscription_id is None and saved.claim_digest is None
    assert saved.attempt_count==int(started)
    assert service.acknowledge(ticket,Outcome.ACCEPTED)['status']=='STALE'
    assert len(rows(w,NotificationDeliveryAttempt))==int(started)


@pytest.mark.parametrize('channel',['EMAIL','TELEGRAM'])
def test_existing_processors_have_no_transaction_or_coordination_lock_at_sink_entry(telegram_graph,monkeypatch,channel):
    from sqlalchemy import event,text
    from sqlalchemy.engine import Engine
    from backend.app.email_delivery.transport import LocalEmailSink
    from backend.tests.integration.test_email_postgresql import process
    from backend.app.telegram.transport import LocalTelegramSink
    from backend.tests.integration.test_telegram_postgresql import tg_process
    from backend.tests.integration.test_settings_notifications import ready
    w,a,b=telegram_graph;ready(w);restock(w)
    sink=LocalEmailSink() if channel=='EMAIL' else LocalTelegramSink();original=sink.submit;pids=set();violations=[]
    def capture(c,cursor,statement,parameters,context,many):
        if statement.lstrip().upper().startswith('LOCK TABLE STOCKTRACKER.USER_SETTINGS'):
            pids.add(c.connection.driver_connection.info.backend_pid)
    def checked(message):
        with w.databases.application.connect() as c:
            for pid in pids:
                active=c.scalar(text("SELECT EXISTS(SELECT 1 FROM pg_stat_activity WHERE pid=:pid AND xact_start IS NOT NULL)"),{'pid':pid})
                if active:violations.append(pid)
        return original(message)
    event.listen(Engine,'before_cursor_execute',capture);monkeypatch.setattr(sink,'submit',checked)
    try:
        result=process(w,sink) if channel=='EMAIL' else tg_process(w,sink)
        assert (result.accepted if channel=='EMAIL' else result['accepted'])==(2 if channel=='EMAIL' else 1)
    finally:event.remove(Engine,'before_cursor_execute',capture)
    assert pids and not violations,'A processing transaction remained open during local sink execution.'


def test_ack_requires_a_started_attempt_and_begin_cannot_be_replayed(email_graph):
    from backend.app.notification_delivery.contracts import Outcome
    w,a,b=email_graph;restock(w);service=engine_service(w)
    ticket=service.claim('EMAIL',limit=1)[0]
    assert service.acknowledge(ticket,Outcome.ACCEPTED)['status']=='STALE'
    assert not rows(w,NotificationDeliveryAttempt)
    assert service.begin(ticket) is not None and service.begin(ticket) is None
    assert next(r for r in rows(w) if r.id==ticket.job_id).attempt_count==1


@pytest.mark.parametrize('mode',['disabled','global_pause','subscription_pause','notifications','email_preference',
    'consent','contact','authorization_epoch','product'])
def test_current_authorization_is_rechecked_between_claim_and_begin(email_graph,mode):
    from uuid import uuid4
    from sqlalchemy import update
    from backend.app.database.models import User,Product
    from backend.tests.integration.test_settings_postgresql import settings,tracking
    w,a,b=email_graph;restock(w);service=engine_service(w);tickets=service.claim('EMAIL',limit=20)
    own=next(r for r in rows(w) if r.channel=='EMAIL' and r.recipient_id==w.users[0])
    if mode=='global_pause':settings(w,paused=True)
    elif mode=='subscription_pause':tracking(w,a,paused=True)
    elif mode=='notifications':settings(w,notifications_enabled=False)
    elif mode=='email_preference':settings(w,email_enabled=False)
    else:
        with w.databases.application.begin() as c:
            if mode=='disabled':c.execute(update(User).where(User.id==w.users[0]).values(status='DISABLED'))
            elif mode=='consent':c.execute(update(User).where(User.id==w.users[0]).values(email_consented_at=None,email_authorization_id=None))
            elif mode=='authorization_epoch':c.execute(update(User).where(User.id==w.users[0]).values(email_authorization_id=uuid4()))
            elif mode=='contact':c.execute(update(User).where(User.id==w.users[0]).values(email='fictional-changed-'+uuid4().hex+'@example.invalid',
                email_verified_at=None,email_verified_digest=None,email_consented_at=None,email_authorization_id=None))
            else:c.execute(update(Product).where(Product.id==own.product_id).values(display_name='[SIMULATED] Changed test identity'))
    ticket=next(t for t in tickets if t.job_id==own.id)
    assert service.begin(ticket) is None
    saved=next(r for r in rows(w) if r.id==own.id)
    assert saved.state=='CANCELED' and saved.attempt_count==0 and saved.claim_digest is None
    assert not rows(w,NotificationDeliveryAttempt)


def test_email_retry_budget_backoff_and_attempt_identity_survive_service_restarts(email_graph):
    from backend.app.notification_delivery.contracts import Outcome
    w,a,b=email_graph;restock(w);now=clock_after_work(w)
    for number in (1,2,3):
        service=engine_service(w,lambda:now[0]);tickets=service.claim('EMAIL',limit=20);assert len(tickets)==2
        for ticket in tickets:
            assert service.begin(ticket) is not None
            receipt=service.acknowledge(ticket,Outcome.RETRYABLE_FAILURE)
            assert receipt['state']==('RETRY' if number<3 else 'FAILED')
        assert service.claim('EMAIL',limit=20)==[]
        if number<3:
            delay=30*2**(number-1)
            assert all(r.available_at==now[0]+timedelta(seconds=delay) for r in rows(w) if r.channel=='EMAIL')
            now[0]+=timedelta(seconds=delay-1);assert engine_service(w,lambda:now[0]).claim('EMAIL',limit=20)==[]
            now[0]+=timedelta(seconds=1)
    attempts=rows(w,NotificationDeliveryAttempt)
    assert len(attempts)==len(rows(w,EmailTestAttempt))==6
    assert len({r.claim_digest for r in attempts})==6
    assert all(r.terminal_reason=='ATTEMPTS_EXHAUSTED' and r.attempt_count==3 for r in rows(w) if r.channel=='EMAIL')


def test_expired_ack_is_classified_uncertain_and_old_work_is_not_reselected(email_graph):
    from backend.app.notification_delivery.contracts import Outcome
    w,a,b=email_graph;restock(w);now=clock_after_work(w);service=engine_service(w,lambda:now[0])
    ticket=service.claim('EMAIL',limit=1)[0];service.begin(ticket);now[0]+=timedelta(seconds=31)
    assert service.acknowledge(ticket,Outcome.ACCEPTED)=={'status':'EXPIRED','state':'FAILED'}
    assert rows(w,NotificationDeliveryAttempt)[0].outcome=='TEST_AMBIGUOUS'
    assert all(t.job_id!=ticket.job_id for t in service.claim('EMAIL',limit=20))


def test_confirmed_ack_rollback_never_counts_as_deduplication_or_success(email_graph,monkeypatch):
    from backend.app.email_delivery import processor
    from backend.app.notification_delivery.contracts import Outcome,DeliveryFailure
    w,a,b=email_graph;restock(w);service=engine_service(w);ticket=service.claim('EMAIL',limit=1)[0];service.begin(ticket)
    original=processor.record_attempt
    def failed(*args,**kwargs):raise RuntimeError('FICTIONAL_PRIVATE_ACK_DETAILS')
    monkeypatch.setattr(processor,'record_attempt',failed)
    with pytest.raises(DeliveryFailure) as caught:service.acknowledge(ticket,Outcome.ACCEPTED)
    assert 'FICTIONAL_PRIVATE' not in str(caught.value)
    saved=next(r for r in rows(w) if r.id==ticket.job_id)
    assert saved.dispatch_started_at is not None and saved.state=='PENDING' and saved.attempt_count==1
    assert not rows(w,NotificationDeliveryAttempt) and not rows(w,EmailTestAttempt)
    monkeypatch.setattr(processor,'record_attempt',original)
    # Retry persistence of the already known test result, never invoke transport again.
    assert service.acknowledge(ticket,Outcome.ACCEPTED)['status']=='ACKNOWLEDGED'
    assert len(rows(w,NotificationDeliveryAttempt))==1


def test_stale_work_is_canceled_without_attempt_and_append_only_permissions_hold(email_graph):
    from sqlalchemy import text
    from sqlalchemy.exc import ProgrammingError
    w,a,b=email_graph;restock(w);now=clock_after_work(w);now[0]+=timedelta(hours=24,seconds=1)
    service=engine_service(w,lambda:now[0]);assert service.claim('EMAIL',limit=20)==[]
    assert all(r.state=='CANCELED' and r.attempt_count==0 for r in rows(w) if r.channel=='EMAIL')
    with w.databases.application.connect() as c:
        with pytest.raises(ProgrammingError) as caught:c.execute(text('UPDATE stocktracker.notification_delivery_attempts SET outcome=outcome'))
        assert caught.value.orig.sqlstate=='42501';c.rollback()


def test_aggregate_inspection_and_retention_are_read_only_and_preserve_all_history(email_graph):
    import json
    from backend.app.email_delivery.transport import LocalEmailSink
    from backend.tests.integration.test_email_postgresql import process
    from backend.app.notification_delivery.ops import inspect_work,plan_retention
    w,a,b=email_graph;restock(w);assert process(w,LocalEmailSink()).accepted==2
    before={model.__tablename__:{r.id for r in rows(w,model)} for model in (NotificationOutbox,NotificationDeliveryAttempt,EmailTestAttempt)}
    result=inspect_work(engine_service(w));assert result['counts']['test_accepted']==2 and result['externally_delivered']==0
    plan=plan_retention(engine_service(w),days=1)
    assert plan['deletions_planned']==0 and plan['retained']['internal_history']==2 and plan['retained']['classified_attempt_identities']==2
    assert before=={model.__tablename__:{r.id for r in rows(w,model)} for model in (NotificationOutbox,NotificationDeliveryAttempt,EmailTestAttempt)}
    assert not any(value in json.dumps(result)+json.dumps(plan) for value in w.tokens)


def test_pre_reliability_email_ambiguity_is_retained_and_not_double_counted(email_graph):
    from sqlalchemy import update
    from backend.app.notification_delivery.ops import inspect_work,plan_retention
    from backend.app.notification_delivery.contracts import Outcome
    w,a,b=email_graph;restock(w)
    legacy=next(r for r in rows(w) if r.channel=='EMAIL')
    with w.databases.application.begin() as c:
        now=c.scalar(select(func.clock_timestamp()))
        c.execute(update(NotificationOutbox).where(NotificationOutbox.id==legacy.id).values(
            state='FAILED',attempt_count=1,last_attempted_at=now))
        c.execute(EmailTestAttempt.__table__.insert().values(outbox_id=legacy.id,
            attempt_number=1,attempted_at=now,outcome='TEST_AMBIGUOUS',simulated=True))
    service=engine_service(w)
    assert inspect_work(service)['counts']['ambiguous_needs_review']==1
    assert plan_retention(service)['unresolved_ambiguities_retained']==1
    assert not rows(w,NotificationDeliveryAttempt)
    ticket=service.claim('EMAIL',limit=1)[0];service.begin(ticket);service.acknowledge(ticket,Outcome.AMBIGUOUS)
    # New EMAIL ambiguity appears in both ledgers but represents only one work item.
    assert len(rows(w,EmailTestAttempt))==2 and len(rows(w,NotificationDeliveryAttempt))==1
    assert inspect_work(service)['counts']['ambiguous_needs_review']==2
    assert plan_retention(service)['unresolved_ambiguities_retained']==2


@pytest.mark.parametrize('outcome,reason',[('TEST_ACCEPTED','LOCAL_TEST_ACCEPTED'),('TEST_FAILED','PERMANENT_FAILURE'),('TEST_AMBIGUOUS','AMBIGUOUS')])
def test_telegram_remains_one_attempt_with_durable_classification(telegram_graph,outcome,reason):
    from backend.app.telegram.transport import LocalTelegramSink,TestOutcome
    from backend.tests.integration.test_telegram_postgresql import telegram_ready,tg_process
    w,a,b=telegram_graph;telegram_ready(w);restock(w)
    result=tg_process(w,LocalTelegramSink((TestOutcome(outcome),)))
    assert result['attempted']==1 and result['accepted']==int(outcome=='TEST_ACCEPTED') and result['externally_delivered']==0
    job=next(r for r in rows(w) if r.channel=='TELEGRAM')
    assert job.terminal_reason==reason and job.attempt_count==1 and job.delivered_at is None
    assert tg_process(w)['attempted']==0
    attempts=rows(w,NotificationDeliveryAttempt)
    assert len(attempts)==1 and attempts[0].channel=='TELEGRAM'


def test_revocation_after_dispatch_start_is_visible_as_uncertain_in_diagnostics(email_graph):
    from backend.app.notification_delivery.contracts import Outcome
    from backend.app.notification_delivery.ops import inspect_work,plan_retention
    from backend.tests.integration.test_settings_postgresql import settings
    w,a,b=email_graph;restock(w);service=engine_service(w)
    tickets=service.claim('EMAIL',limit=20)
    own=next(r for r in rows(w) if r.channel=='EMAIL' and r.recipient_id==w.users[0])
    ticket=next(t for t in tickets if t.job_id==own.id);service.begin(ticket)
    settings(w,email_enabled=False)
    assert service.acknowledge(ticket,Outcome.ACCEPTED)=={'status':'CANCELED','state':'CANCELED'}
    assert inspect_work(service)['counts']['revoked_after_dispatch_needs_review']==1
    assert plan_retention(service)['unresolved_ambiguities_retained']==1
    assert rows(w,NotificationDeliveryAttempt)[0].outcome=='TEST_AUTHORIZATION_REVOKED'


def test_worker_suspended_after_begin_does_not_enter_sink_with_visibly_expired_lease(email_graph,monkeypatch):
    from backend.app.notification_delivery.runner import run
    from backend.app.email_delivery.transport import LocalEmailSink
    w,a,b=email_graph;restock(w);now=clock_after_work(w);service=engine_service(w,lambda:now[0])
    original=service.begin
    def held(ticket):
        result=original(ticket)
        if result is not None:now[0]+=timedelta(seconds=31)
        return result
    monkeypatch.setattr(service,'begin',held);sink=LocalEmailSink()
    result=run(service,'EMAIL',sink,20)
    assert not sink.messages and result['attempted']==0 and result['accepted']==0
    assert rows(w,NotificationDeliveryAttempt)[0].outcome=='TEST_AMBIGUOUS'


@pytest.mark.parametrize('replacement',['binding','epoch','unsubscribe_readd'])
def test_changed_telegram_authorization_cannot_revive_claimed_work(telegram_graph,replacement):
    from sqlalchemy import update
    from uuid import uuid4
    from backend.app.database.models import TelegramBinding
    from backend.tests.integration.test_telegram_postgresql import telegram_ready,link,consent
    from backend.app.notification_delivery.contracts import Outcome
    w,a,b=telegram_graph;telegram_ready(w);restock(w);service=engine_service(w)
    ticket=service.claim('TELEGRAM',limit=1)[0]
    if replacement=='binding':
        assert link(w,number=3)=='TEST_ONLY_LINKED';consent(w)
    elif replacement=='epoch':
        with w.databases.application.begin() as c:c.execute(update(TelegramBinding).where(TelegramBinding.user_id==w.users[0]).values(authorization_id=uuid4()))
    else:
        assert w.call('delete','/api/watchlist/'+a['subscription_id']).status_code==204
        assert w.add(product='SIM-ORBIT-MOUSE').status_code==201
    assert service.begin(ticket) is None
    assert service.acknowledge(ticket,Outcome.ACCEPTED)['status']=='STALE'
    assert service.claim('TELEGRAM',limit=20)==[]
    assert next(r for r in rows(w) if r.id==ticket.job_id).state=='CANCELED'


def test_unexpected_sql_integrity_error_rolls_back_ack_not_successful_deduplication(email_graph,monkeypatch):
    from backend.app.email_delivery import processor
    from backend.app.notification_delivery.contracts import Outcome,DeliveryFailure
    w,a,b=email_graph;restock(w);service=engine_service(w);ticket=service.claim('EMAIL',limit=1)[0];service.begin(ticket)
    original=processor.record_attempt
    def duplicate(session,job,number,now,outcome):
        original(session,job,number,now,outcome)
        original(session,job,number,now,outcome) # Real PostgreSQL23505, not a synthetic exception.
    monkeypatch.setattr(processor,'record_attempt',duplicate)
    with pytest.raises(DeliveryFailure) as caught:service.acknowledge(ticket,Outcome.ACCEPTED)
    assert '23505' not in str(caught.value) and 'duplicate key' not in str(caught.value)
    assert not rows(w,NotificationDeliveryAttempt) and not rows(w,EmailTestAttempt)
    saved=next(r for r in rows(w) if r.id==ticket.job_id)
    assert saved.state=='PENDING' and saved.dispatch_started_at is not None
    monkeypatch.setattr(processor,'record_attempt',original)
    assert service.acknowledge(ticket,Outcome.ACCEPTED)['status']=='ACKNOWLEDGED'
    assert len(rows(w,NotificationDeliveryAttempt))==len(rows(w,EmailTestAttempt))==1


@pytest.mark.parametrize('values,constraint',[
    ({'lease_generation':-1},'ck_notification_outbox_lease_generation'),
    ({'claim_digest':'a'*64},'ck_notification_outbox_lease_shape'),
    ({'terminal_reason':'AMBIGUOUS'},'ck_notification_outbox_terminal_reason'),
    ({'state':'FAILED','attempt_count':4,'last_attempted_at':func.clock_timestamp()},'ck_notification_outbox_delivery_attempt_limit'),
])
def test_database_rejects_invalid_lease_and_terminal_shapes(email_graph,values,constraint):
    from sqlalchemy import update
    from sqlalchemy.exc import IntegrityError
    w,a,b=email_graph;restock(w);job=next(r for r in rows(w) if r.channel=='EMAIL')
    with w.databases.application.connect() as c:
        with pytest.raises(IntegrityError) as caught:c.execute(update(NotificationOutbox).where(NotificationOutbox.id==job.id).values(**values))
        assert caught.value.orig.sqlstate=='23514'
        assert caught.value.orig.diag.constraint_name==constraint
        c.rollback()
    assert next(r for r in rows(w) if r.id==job.id).state=='PENDING'


def test_legacy_telegram_unknown_failure_is_visible_without_fabricated_evidence(telegram_graph):
    from sqlalchemy import update
    from backend.tests.integration.test_telegram_postgresql import telegram_ready
    from backend.app.notification_delivery.ops import inspect_work,plan_retention
    w,a,b=telegram_graph;telegram_ready(w);restock(w)
    with w.databases.application.begin() as c:
        now=c.scalar(select(func.clock_timestamp()))
        c.execute(update(NotificationOutbox).where(NotificationOutbox.channel=='TELEGRAM').values(state='FAILED',attempt_count=1,last_attempted_at=now))
    service=engine_service(w)
    assert inspect_work(service)['counts']['legacy_unknown_failure_needs_review']==1
    assert plan_retention(service)['unresolved_ambiguities_retained']==1
    assert service.claim('TELEGRAM',limit=20)==[] and not rows(w,NotificationDeliveryAttempt)


@pytest.mark.parametrize('channel',['INTERNAL','TELEGRAM'])
@pytest.mark.parametrize('already_active',[False,True])
def test_connection_cancellation_keeps_outer_transaction_ownership(telegram_graph,channel,already_active):
    from backend.app.database.models import UserSubscription
    from backend.app.notifications.coordination import coordinate
    from backend.app.notifications.storage import cancel_subscription
    from backend.app.telegram.service import cancel_pending
    from backend.tests.integration.test_telegram_postgresql import telegram_ready
    from uuid import UUID
    w,a,b=telegram_graph;telegram_ready(w);restock(w)
    before={r.id:(r.state,r.subscription_id) for r in rows(w)}
    with w.databases.application.connect() as c:
        transaction=c.begin() if already_active else None
        if already_active:
            coordinate(c)
            c.execute(select(UserSubscription.id).where(UserSubscription.id==UUID(a['subscription_id'])).with_for_update())
        if channel=='INTERNAL':cancel_subscription(c,UUID(a['subscription_id']))
        else:cancel_pending(c,w.users[0])
        assert c.in_transaction(),'Cancellation committed a caller-owned Connection.'
        if transaction is not None:assert transaction.is_active
        c.rollback()
    assert {r.id:(r.state,r.subscription_id) for r in rows(w)}==before


def test_expired_pre_dispatch_recovery_suppresses_current_opt_out_without_attempt(email_graph):
    from backend.tests.integration.test_settings_postgresql import settings
    w,a,b=email_graph;restock(w);now=clock_after_work(w);service=engine_service(w,lambda:now[0])
    assert len(service.claim('EMAIL',limit=20))==2
    settings(w,email_enabled=False);now[0]+=timedelta(seconds=31)
    assert service.recover()=={'recovered':1,'ambiguous':0,'canceled':1}
    own=next(r for r in rows(w) if r.recipient_id==w.users[0] and r.channel=='EMAIL')
    assert own.state=='CANCELED' and own.attempt_count==0 and own.claim_digest is None
    assert not rows(w,NotificationDeliveryAttempt) and not rows(w,EmailTestAttempt)
