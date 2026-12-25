"""Real read-only operations on exact fictional fixtures; no second pytest process."""
import json
from datetime import timedelta
from dataclasses import replace
import pytest
from sqlalchemy import event,select,text,update
from sqlalchemy.exc import DBAPIError
from backend.app.database.models import User,UserSubscription,UserSettings,Product,StockCheckAttempt,NotificationOutbox
from backend.tests.integration.test_scheduler_postgresql import scheduled,observations,watch,rows,PAST
from backend.tests.integration.test_email_postgresql import email_graph,restock
from backend.tests.integration.test_notification_delivery_postgresql import engine_service,clock_after_work

pytestmark=pytest.mark.db_integration


def inspect(target,action,**kwargs):
    from backend.app.operations.diagnostics import inspect_target
    return inspect_target(target,action,**kwargs)


@pytest.mark.parametrize('role',['application','migration'])
def test_database_diagnostics_reuse_actual_schema_and_permission_checks(databases,role):
    target=databases.app_target if role=='application' else databases.migration_target
    result=inspect(target,'database')
    assert result['revision']=='20261225_0036' and len(result['tables'])==40
    assert result['constraints']==300 and result['non_primary_indexes']==82
    assert result['database']=='stocktracker_v2_test' and result['current_role']==target.role==result['session_role']
    assert result['read_only'] is True and result['drift'] is False and result['permissions']=='RESTRICTED'
    assert result['server_version']=='18.6'
    assert len(result['constraint_names'])==300 and len(result['index_names'])==82


@pytest.mark.parametrize('action',['status','database','scheduler','notifications','retention'])
def test_empty_database_diagnostics_are_bounded_private_and_do_not_write(databases,action):
    result=inspect(databases.app_target,action)
    output=json.dumps(result)
    assert len(output)<30000
    # Schema inventory legitimately includes constraint names containing "digest";
    # those names are not credential values. Reject actual payload formats instead.
    assert '$argon2id$' not in output and 'Bearer ' not in output and '://' not in output
    if action=='status':
        assert result['scheduler']['worker_liveness']=='UNKNOWN'
        assert result['notifications']['worker_liveness']=='UNKNOWN'
        assert result['external_provider']=='DISABLED' and result['external_delivery']=='DISABLED'
    with databases.application.connect() as c:
        for name in ('users','stock_check_attempts','notification_outbox'):
            assert c.scalar(text('SELECT count(*) FROM stocktracker.'+name))==0


def test_readonly_adapter_is_enforced_by_postgresql_and_closes_failed_connections(databases):
    from backend.app.operations.diagnostics import readonly
    with pytest.raises(Exception):
        with readonly(databases.app_target) as session:
            assert session.scalar(text('SHOW transaction_read_only'))=='on'
            session.execute(text('UPDATE stocktracker.users SET scheduler_turn=scheduler_turn'))
    assert inspect(databases.app_target,'database')['read_only'] is True


@pytest.mark.parametrize('state,want_due,want_future,want_paused,want_disabled,want_cooldown',[
    ('due',2,0,0,0,0),('future',0,2,0,0,0),('paused',0,0,2,0,0),
    ('disabled',0,0,0,2,0),('global_pause',0,0,0,0,0),('cooldown',2,0,0,0,1)])
def test_scheduler_inspection_preserves_due_fairness_cooldown_and_shared_progress(
    scheduled,state,want_due,want_future,want_paused,want_disabled,want_cooldown):
    w,a,b=scheduled
    with w.databases.application.begin() as c:
        now=c.scalar(select(text('clock_timestamp()')))
        if state=='future':c.execute(update(UserSubscription).values(next_check_at=now+timedelta(hours=1)))
        elif state=='paused':c.execute(update(UserSubscription).values(status='PAUSED'))
        elif state=='disabled':c.execute(update(User).values(status='DISABLED'))
        elif state=='global_pause':
            for owner in w.users:c.execute(UserSettings.__table__.insert().values(user_id=owner,paused=True))
        elif state=='cooldown':c.execute(update(Product).values(scheduler_failures=1,scheduler_retry_at=now+timedelta(hours=1)))
    before=[(r.id,r.next_check_at) for r in rows(w,UserSubscription)]
    result=inspect(w.databases.app_target,'scheduler')
    assert result['due_subscriptions']==want_due and result['future_subscriptions']==want_future
    assert result['paused_subscriptions']==want_paused and result['disabled_account_subscriptions']==want_disabled
    assert result['cooldown_products']==want_cooldown
    assert result['distinct_due_products']==int(want_due>0)
    assert result['globally_paused_accounts']==(2 if state=='global_pause' else 0)
    assert result['worker_liveness']=='UNKNOWN' and result['provider']=='MOCK_ONLY'
    assert [(r.id,r.next_check_at) for r in rows(w,UserSubscription)]==before
    assert not rows(w,StockCheckAttempt) and not rows(w,NotificationOutbox)
    assert {r.scheduler_turn for r in rows(w,User)}=={0}
    output=json.dumps(result)
    assert all(str(owner) not in output and token not in output for owner,token in zip(w.users,w.tokens))


@pytest.mark.parametrize('started',[False,True])
def test_notification_inspection_distinguishes_expired_undispatched_and_uncertain(email_graph,started):
    w,a,b=email_graph;restock(w);now=clock_after_work(w);service=engine_service(w,lambda:now[0])
    ticket=service.claim('EMAIL',limit=1)[0]
    if started:assert service.begin(ticket) is not None
    # Inspect future expiry using a read-only trusted clock injection, never change lease timestamps.
    result=inspect(w.databases.app_target,'notifications',now=now[0]+timedelta(seconds=31))
    assert result['expired_pre_dispatch']==int(not started)
    assert result['expired_started_uncertain']==int(started)
    assert result['ambiguity_review_work']==int(started)
    retained=inspect(w.databases.app_target,'retention',now=now[0]+timedelta(seconds=31))
    assert retained['unresolved_ambiguities_retained']==int(started)
    assert result['internal_history']==2 and result['channels']['EMAIL']['total']==2
    assert result['channels']['TELEGRAM']['total']==0
    assert len(rows(w,StockCheckAttempt))==3  # restock fixture saves three observations
    assert all(r.delivered_at is None for r in rows(w,NotificationOutbox))
    output=json.dumps(result)
    assert ticket.token not in output and str(ticket.job_id) not in output


def test_dual_ledgers_and_legacy_email_ambiguity_count_work_once(email_graph):
    from backend.app.notification_delivery.contracts import Outcome
    w,a,b=email_graph;restock(w);service=engine_service(w)
    ticket=service.claim('EMAIL',limit=1)[0];assert service.begin(ticket)
    service.acknowledge(ticket,Outcome.AMBIGUOUS)
    result=inspect(w.databases.app_target,'notifications')
    assert result['ambiguity_review_work']==1 and result['channels']['EMAIL']['ambiguous_needs_review']==1
    retention=inspect(w.databases.app_target,'retention')
    assert retention['deletions_planned']==0 and retention['unresolved_ambiguities_retained']==1
    assert retention['retained']['shared_observations']==3 and len(retention['storage'])==40


def test_wrong_authenticated_target_rejected_without_changes(databases):
    from backend.app.operations.diagnostics import OperationFailure
    with pytest.raises(OperationFailure):inspect(replace(databases.app_target,database='stocktracker_v2'),'database')


def test_retention_reports_expired_auth_and_disabled_accounts_without_deleting(db_session,graph):
    from datetime import UTC,datetime
    from hashlib import sha256
    from uuid import uuid4
    from backend.app.auth.models import AuthSession,AuthRateLimit
    from backend.app.operations.diagnostics import retention_summary
    user,product,subscription,settings=graph;now=datetime.now(UTC)
    user.status='DISABLED'
    db_session.add(AuthSession(user_id=user.id,token_digest=sha256(uuid4().bytes).hexdigest(),
        created_at=now-timedelta(hours=2),expires_at=now-timedelta(hours=1),revoked_at=now-timedelta(minutes=90)))
    db_session.add(AuthRateLimit(key_digest=sha256(uuid4().bytes).hexdigest(),window_started_at=now-timedelta(minutes=16),attempts=1))
    db_session.flush()
    result=retention_summary(db_session,now,30)
    assert result['state_inventory']['expired_sessions']==1
    assert result['state_inventory']['revoked_sessions']==1
    assert result['state_inventory']['expired_rate_windows']==1
    assert result['state_inventory']['disabled_accounts']==1
    assert result['deletions_planned']==0
    assert db_session.scalar(select(text('count(*)')).select_from(AuthSession))==1


@pytest.mark.parametrize('failure',['authenticated_role','schema_revision'])
def test_actual_identity_and_schema_mismatches_fail_closed(databases,monkeypatch,failure):
    from backend.app.operations import diagnostics
    from backend.app.database.session import build_engine
    if failure=='authenticated_role':
        monkeypatch.setattr(diagnostics,'build_engine',lambda _:build_engine(databases.migration_target.settings))
    else:
        original=diagnostics.migrations.verify_schema
        monkeypatch.setattr(diagnostics.migrations,'verify_schema',lambda c:original(c,revision='20261017_0009'))
    with pytest.raises(diagnostics.OperationFailure) as caught:inspect(databases.app_target,'database')
    assert caught.value.error==('DATABASE_SAFETY_REJECTED' if failure=='authenticated_role' else 'SCHEMA_NOT_READY')
