"""Guarded synthetic quota accounts only; no provider adapters or credentials."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4
import os,subprocess,sys,time
import pytest
from sqlalchemy import event,text
from sqlalchemy.exc import SQLAlchemyError,ProgrammingError,IntegrityError

pytestmark=pytest.mark.db_integration


def test_quota_schema_exists(databases):
    with databases.application.connect() as connection:
        assert connection.scalar(text("SELECT to_regclass('stocktracker.provider_quota_windows') IS NOT NULL"))
        assert connection.scalar(text("SELECT to_regclass('stocktracker.provider_quota_reservations') IS NOT NULL"))


@pytest.fixture
def quota(databases):
    from backend.app.quotas.domain import FreeQuotaWindow
    from backend.app.quotas.service import QuotaLedger,provision_window
    with databases.application.connect() as connection:now=connection.scalar(text('SELECT clock_timestamp()'))
    policy=FreeQuotaWindow(provider_id='amazon-scraper-api', starts_at=now-timedelta(hours=1),
        ends_at=now+timedelta(days=1),verified_at=now-timedelta(seconds=1),
        verified_until=now+timedelta(hours=1),free_grant=5000,verified_remaining=5000,cap=20,
        evidence_id=uuid4(),entitlement_verified=True,boundary_verified=True,paid_spend_blocked=True)
    windows=[]
    def provision(value):
        result=provision_window(databases.migration_target,value)
        windows.append(result)
        return result
    with QuotaLedger(databases.app_target) as ledger:
        q=SimpleNamespace(ledger=ledger,databases=databases,policy=policy,provision=provision,windows=windows)
        try:
            q.window=provision(policy)
            yield q
        finally:
            # Only this test's committed synthetic ledger, never a database reset.
            with databases.migration.begin() as connection:
                for window in windows:
                    connection.execute(text('DELETE FROM stocktracker.provider_quota_reservations WHERE window_id=:id'),{'id':window})
                    connection.execute(text('DELETE FROM stocktracker.provider_quota_windows WHERE id=:id'),{'id':window})


def test_missing_entitlement_fails_closed(databases):
    from backend.app.quotas.service import QuotaLedger,QuotaDenied
    with QuotaLedger(databases.app_target) as ledger:
        with pytest.raises(QuotaDenied):ledger.reserve('amazon-scraper-api',uuid4())
        with pytest.raises(QuotaDenied):ledger.reserve('clair',uuid4())


def test_reservation_is_durable_and_idempotent(quota):
    q=quota;key=uuid4()
    first=q.ledger.reserve(q.policy.provider_id,key)
    repeated=q.ledger.reserve(q.policy.provider_id,key)
    assert first.id==repeated.id and not first.replayed and repeated.replayed
    assert first.units==5 and first.state=='RESERVED'
    assert q.ledger.balance(q.policy.provider_id).used==5
    from backend.app.quotas.service import QuotaLedger
    with QuotaLedger(q.databases.app_target) as restarted:
        assert restarted.balance(q.policy.provider_id).used==5
        assert restarted.reserve(q.policy.provider_id,key).id==first.id


def test_concurrent_requests_never_exceed_conservative_cap(quota):
    from backend.app.quotas.service import QuotaDenied
    q=quota
    def attempt(_):
        try:return q.ledger.reserve(q.policy.provider_id,uuid4())
        except QuotaDenied:return None
    with ThreadPoolExecutor(max_workers=8) as pool:results=list(pool.map(attempt,range(12)))
    assert sum(row is not None for row in results)==4
    balance=q.ledger.balance(q.policy.provider_id)
    assert balance.used==20 and balance.remaining==0


def test_concurrent_duplicate_keys_charge_once(quota):
    q=quota;key=uuid4()
    with ThreadPoolExecutor(max_workers=6) as pool:
        rows=list(pool.map(lambda _:q.ledger.reserve(q.policy.provider_id,key),range(6)))
    assert len({row.id for row in rows})==1 and sum(not row.replayed for row in rows)==1
    assert q.ledger.balance(q.policy.provider_id).used==5


def test_independent_providers_do_not_share_credits_or_idempotency_keys(quota):
    q=quota
    q.provision(replace(q.policy,provider_id='clair',free_grant=200,verified_remaining=200,cap=4))
    key=uuid4();a=q.ledger.reserve('amazon-scraper-api',key);b=q.ledger.reserve('clair',key)
    assert a.units==5 and b.units==1 and a.window_id!=b.window_id
    assert q.ledger.balance('clair').used==1 and q.ledger.balance('amazon-scraper-api').used==5


def test_dispatch_is_committed_once_and_unknown_billing_is_never_refunded(quota):
    from backend.app.quotas.service import QuotaDenied
    q=quota;provider=q.policy.provider_id;key=uuid4();q.ledger.reserve(provider,key)
    assert q.ledger.begin_dispatch(provider,key) is True
    assert q.ledger.begin_dispatch(provider,key) is False
    assert q.ledger.settle(provider,key,'UNCERTAIN').state=='UNCERTAIN'
    with pytest.raises(QuotaDenied):q.ledger.settle(provider,key,'RELEASED',not_sent=True)
    assert q.ledger.balance(provider).used==5
    assert q.ledger.settle(provider,key,'CHARGED').state=='CHARGED'
    assert q.ledger.settle(provider,key,'CHARGED').state=='CHARGED'
    with pytest.raises(QuotaDenied):q.ledger.settle(provider,key,'RELEASED',not_sent=True)
    with pytest.raises(QuotaDenied):q.ledger.settle(provider,key,'UNCERTAIN')
    assert q.ledger.balance(provider).used==5


def test_only_proven_unsent_reservations_can_be_released(quota):
    from backend.app.quotas.service import QuotaDenied
    q=quota;provider=q.policy.provider_id;key=uuid4();q.ledger.reserve(provider,key)
    with pytest.raises(QuotaDenied):q.ledger.settle(provider,key,'RELEASED')
    assert q.ledger.settle(provider,key,'RELEASED',not_sent=True).state=='RELEASED'
    assert q.ledger.settle(provider,key,'RELEASED',not_sent=True).state=='RELEASED'
    assert q.ledger.balance(provider).used==0
    assert q.ledger.begin_dispatch(provider,key) is False
    assert q.ledger.reserve(provider,key).replayed


def test_reserve_or_dispatch_commit_failure_grants_no_permission(quota):
    from backend.app.quotas.service import QuotaDenied
    q=quota;provider=q.policy.provider_id;key=uuid4()
    def fail(connection):raise SQLAlchemyError('Synthetic commit failure')
    event.listen(q.ledger._engine,'commit',fail,once=True)
    with pytest.raises(QuotaDenied):q.ledger.reserve(provider,key)
    # SQLAlchemy's once wrapper remains registered; remove before reusing it.
    event.remove(q.ledger._engine,'commit',fail)
    assert q.ledger.balance(provider).used==0
    q.ledger.reserve(provider,key)
    event.listen(q.ledger._engine,'commit',fail,once=True)
    with pytest.raises(QuotaDenied):q.ledger.begin_dispatch(provider,key)
    assert q.ledger.reserve(provider,key).state=='RESERVED'
    assert q.ledger.balance(provider).used==5


def test_expired_evidence_or_boundary_cannot_dispatch_or_reset_quota(quota):
    from backend.app.quotas.service import QuotaDenied
    q=quota;provider=q.policy.provider_id;key=uuid4();q.ledger.reserve(provider,key)
    with q.databases.migration.begin() as connection:
        connection.execute(text("UPDATE stocktracker.provider_quota_windows SET verified_at=clock_timestamp()-interval '2 seconds',verified_until=clock_timestamp()-interval '1 second' WHERE id=:id"),{'id':q.window})
    with pytest.raises(QuotaDenied):q.ledger.reserve(provider,uuid4())
    with pytest.raises(QuotaDenied):q.ledger.begin_dispatch(provider,key)
    assert q.ledger.reserve(provider,key).replayed
    with q.databases.application.connect() as connection:
        assert connection.scalar(text('SELECT count(*) FROM stocktracker.provider_quota_reservations WHERE window_id=:id'),{'id':q.window})==1


def test_provisioning_cannot_overlap_or_top_up_existing_window(quota):
    from backend.app.quotas.service import QuotaDenied,provision_window
    q=quota
    with pytest.raises(QuotaDenied):q.provision(replace(q.policy,evidence_id=uuid4()))
    with pytest.raises(QuotaDenied):provision_window(q.databases.app_target,q.policy)


def test_restrictive_database_permissions_protect_budget_and_consumed_ledger(quota):
    q=quota;q.ledger.reserve(q.policy.provider_id,uuid4())
    for sql in ("UPDATE stocktracker.provider_quota_windows SET cap=4999",'DELETE FROM stocktracker.provider_quota_windows','DELETE FROM stocktracker.provider_quota_reservations',
                'UPDATE stocktracker.provider_quota_reservations SET units=1',
                "UPDATE stocktracker.provider_quota_reservations SET request_id=gen_random_uuid()"):
        with q.databases.application.connect() as connection:
            with pytest.raises(ProgrammingError) as caught:connection.execute(text(sql))
            assert caught.value.orig.sqlstate=='42501'


@pytest.mark.parametrize('mutation',["state='PAID'","state='RELEASED'","dispatched_at=clock_timestamp()","settled_at=clock_timestamp()"])
def test_sql_integrity_rejects_cost_and_lifecycle_inconsistency(quota,mutation):
    q=quota;row=q.ledger.reserve(q.policy.provider_id,uuid4())
    with q.databases.application.connect() as connection:
        with pytest.raises(IntegrityError):connection.execute(text('UPDATE stocktracker.provider_quota_reservations SET '+mutation+' WHERE id=:id'),{'id':row.id})


@pytest.mark.parametrize('phase',['reserve','dispatch'])
def test_process_exit_leaves_reserved_or_uncertain_quota_consumed(quota,phase):
    q=quota;key=uuid4()
    # Existing private test settings stay in the child environment, never arguments/output.
    environment=os.environ.copy()
    environment['TEST_DATABASE_URL']=q.databases.app_target.settings.url.render_as_string(hide_password=False)
    script="""import os
from uuid import UUID
from backend.app.database import migrations as m
from backend.app.quotas.service import QuotaLedger
with QuotaLedger(m.load_target('test','application')) as ledger:
 ledger.reserve('amazon-scraper-api',UUID(os.environ['R3A_TEST_REQUEST_ID']))
 if os.environ['R3A_TEST_PHASE']=='dispatch':
  assert ledger.begin_dispatch('amazon-scraper-api',UUID(os.environ['R3A_TEST_REQUEST_ID']))
 os._exit(23)
"""
    environment['R3A_TEST_REQUEST_ID']=str(key)
    environment['R3A_TEST_PHASE']=phase
    result=subprocess.run([sys.executable,'-B','-c',script],env=environment,capture_output=True,timeout=20)
    assert result.returncode==23 and result.stdout==b'' and result.stderr==b''
    assert q.ledger.balance(q.policy.provider_id).used==5
    assert q.ledger.reserve(q.policy.provider_id,key).replayed
    if phase=='dispatch':assert q.ledger.begin_dispatch(q.policy.provider_id,key) is False


@pytest.mark.parametrize('mutation',[
    'cap=5000','cap=0','unit_cost=1','free_grant=5001','entitlement_verified=false',
    'boundary_verified=false','paid_spend_blocked=false','verified_remaining=cap-1',
    "verified_until=ends_at+interval '1 hour'","starts_at='-infinity'::timestamptz",'verified_at=NULL',
])
def test_database_rejects_unsafe_entitlement_definitions(quota,mutation):
    with quota.databases.migration.connect() as connection:
        with pytest.raises(IntegrityError):
            connection.execute(text('UPDATE stocktracker.provider_quota_windows SET '+mutation+' WHERE id=:id'),{'id':quota.window})


def test_ambiguous_administrator_configuration_fails_closed(quota):
    from backend.app.quotas.service import QuotaDenied
    q=quota;identifier=uuid4();q.windows.append(identifier)
    with q.databases.migration.begin() as connection:
        connection.execute(text("""INSERT INTO stocktracker.provider_quota_windows
          (id,provider_id,starts_at,ends_at,verified_at,verified_until,free_grant,verified_remaining,cap,unit_cost,evidence_id,entitlement_verified,boundary_verified,paid_spend_blocked)
          SELECT :new,provider_id,starts_at+interval '1 second',ends_at,verified_at,verified_until,free_grant,verified_remaining,cap,unit_cost,:evidence,entitlement_verified,boundary_verified,paid_spend_blocked
          FROM stocktracker.provider_quota_windows WHERE id=:id"""),{'new':identifier,'evidence':uuid4(),'id':q.window})
    with pytest.raises(QuotaDenied):q.ledger.reserve(q.policy.provider_id,uuid4())


def test_stale_snapshot_isolation_is_denied(quota):
    from backend.app.quotas.service import QuotaDenied
    q=quota
    q.ledger._engine=q.ledger._engine.execution_options(isolation_level='REPEATABLE READ')
    with pytest.raises(QuotaDenied,match='UNSAFE_TRANSACTION_ISOLATION'):
        q.ledger.reserve(q.policy.provider_id,uuid4())


def test_old_window_settlement_cannot_refund_or_reissue_new_period(quota):
    from backend.app.quotas.service import QuotaDenied
    q=quota;provider=q.policy.provider_id;key=uuid4();q.ledger.reserve(provider,key)
    assert q.ledger.begin_dispatch(provider,key)
    # Expire only this synthetic definition to exercise a verified rollover.
    with q.databases.migration.begin() as connection:
        boundary=connection.scalar(text("SELECT clock_timestamp()-interval '1 second'"))
        connection.execute(text('UPDATE stocktracker.provider_quota_windows SET verified_at=:start,verified_until=:end,ends_at=:end WHERE id=:id'),
            {'start':boundary-timedelta(seconds=1),'end':boundary,'id':q.window})
        now=connection.scalar(text('SELECT clock_timestamp()'))
    with pytest.raises(QuotaDenied):q.ledger.reserve(provider,uuid4())
    next_policy=replace(q.policy,starts_at=boundary,ends_at=now+timedelta(days=1),
        verified_at=now,verified_until=now+timedelta(hours=1),evidence_id=uuid4())
    with pytest.raises(QuotaDenied,match='PRIOR_WINDOW_BILLING_UNCERTAIN'):q.provision(next_policy)
    # This synthetic result represents confirmed billing reconciliation, not a refund.
    assert q.ledger.settle(provider,key,'CHARGED').window_id==q.window
    with pytest.raises(QuotaDenied,match='PRIOR_BILLING_REQUIRES_FRESH_VERIFICATION'):q.provision(next_policy)
    with q.databases.application.connect() as c:fresh=c.scalar(text('SELECT clock_timestamp()'))
    next_policy=replace(next_policy,verified_at=fresh,verified_until=fresh+timedelta(hours=1))
    next_window=q.provision(next_policy)
    assert q.ledger.balance(provider).used==0
    assert q.ledger.settle(provider,key,'CHARGED').window_id==q.window
    assert q.ledger.reserve(provider,key).window_id==q.window
    assert q.ledger.begin_dispatch(provider,key) is False
    assert q.ledger.balance(provider).used==0
    assert q.ledger.reserve(provider,uuid4()).window_id==next_window


@pytest.mark.parametrize('operation',['reserve','dispatch'])
def test_prior_uncertainty_blocks_already_provisioned_later_window(quota,operation):
    from backend.app.quotas.service import QuotaDenied
    q=quota;provider=q.policy.provider_id;old_key=uuid4();q.ledger.reserve(provider,old_key)
    with q.databases.migration.begin() as c:
        boundary=c.scalar(text("SELECT clock_timestamp()-interval '1 second'"))
        c.execute(text('UPDATE stocktracker.provider_quota_windows SET verified_at=:start,verified_until=:end,ends_at=:end WHERE id=:id'),{'start':boundary-timedelta(seconds=1),'end':boundary,'id':q.window})
        now=c.scalar(text('SELECT clock_timestamp()'))
    current=q.provision(replace(q.policy,starts_at=boundary,ends_at=now+timedelta(days=1),
        verified_at=now,verified_until=now+timedelta(hours=1),evidence_id=uuid4()))
    current_key=uuid4();q.ledger.reserve(provider,current_key)
    # Late uncertainty must close the later window even after reservation.
    q.ledger.settle(provider,old_key,'UNCERTAIN')
    with pytest.raises(QuotaDenied,match='PRIOR_WINDOW_BILLING_UNCERTAIN'):
        if operation=='reserve':q.ledger.reserve(provider,uuid4())
        else:q.ledger.begin_dispatch(provider,current_key)
    with q.databases.application.connect() as c:
        assert c.scalar(text('SELECT sum(units) FROM stocktracker.provider_quota_reservations WHERE window_id=:id'),{'id':current})==5


def test_late_reconciliation_requires_current_window_reverification(quota):
    from backend.app.quotas.service import QuotaDenied
    q=quota;provider=q.policy.provider_id;key=uuid4();row=q.ledger.reserve(provider,key)
    q.ledger.begin_dispatch(provider,key);q.ledger.settle(provider,key,'CHARGED')
    with q.databases.migration.begin() as c:
        boundary=c.scalar(text("SELECT clock_timestamp()-interval '1 second'"))
        c.execute(text('UPDATE stocktracker.provider_quota_windows SET verified_at=:start,verified_until=:end,ends_at=:end WHERE id=:id'),{'start':boundary-timedelta(seconds=1),'end':boundary,'id':q.window})
        now=c.scalar(text('SELECT clock_timestamp()'))
    current=q.provision(replace(q.policy,starts_at=boundary,ends_at=now+timedelta(days=1),
        verified_at=now,verified_until=now+timedelta(hours=1),evidence_id=uuid4()))
    with q.databases.migration.begin() as c:
        c.execute(text('UPDATE stocktracker.provider_quota_reservations SET settled_at=clock_timestamp() WHERE id=:id'),{'id':row.id})
    with pytest.raises(QuotaDenied,match='PRIOR_BILLING_REQUIRES_FRESH_VERIFICATION'):q.ledger.reserve(provider,uuid4())
    with q.databases.migration.begin() as c:
        c.execute(text("UPDATE stocktracker.provider_quota_windows SET verified_at=clock_timestamp(),verified_until=clock_timestamp()+interval '1 hour' WHERE id=:id"),{'id':current})
    assert q.ledger.reserve(provider,uuid4()).window_id==current


def test_concurrent_dispatch_and_settlement_are_idempotent(quota):
    q=quota;provider=q.policy.provider_id;key=uuid4();q.ledger.reserve(provider,key)
    with ThreadPoolExecutor(max_workers=6) as pool:
        permits=list(pool.map(lambda _:q.ledger.begin_dispatch(provider,key),range(6)))
    assert sum(permits)==1
    with ThreadPoolExecutor(max_workers=6) as pool:
        rows=list(pool.map(lambda _:q.ledger.settle(provider,key,'CHARGED'),range(6)))
    assert len({row.id for row in rows})==1 and q.ledger.balance(provider).used==5


def test_multiple_fresh_processes_share_the_same_limit(quota):
    q=quota;environment=os.environ.copy()
    environment['TEST_DATABASE_URL']=q.databases.app_target.settings.url.render_as_string(hide_password=False)
    script="""from uuid import uuid4
from backend.app.database import migrations as m
from backend.app.quotas.service import QuotaLedger,QuotaDenied
used=0
with QuotaLedger(m.load_target('test','application')) as ledger:
 for _ in range(4):
  try:ledger.reserve('amazon-scraper-api',uuid4());used+=1
  except QuotaDenied:pass
print(used)
"""
    children=[subprocess.Popen([sys.executable,'-B','-c',script],env=environment,stdout=subprocess.PIPE,stderr=subprocess.PIPE) for _ in range(2)]
    try:
        results=[child.communicate(timeout=25) for child in children]
        assert all(child.returncode==0 for child in children)
        assert all(error==b'' for _,error in results)
        assert sum(int(out) for out,_ in results)==4
        assert q.ledger.balance(q.policy.provider_id).used==20
    finally:
        for child in children:
            if child.poll() is None:child.kill();child.wait(timeout=5)


@pytest.mark.parametrize('operation',['reserve','dispatch'])
def test_verification_expiring_while_waiting_for_provider_lock_is_denied(quota,operation):
    from backend.app.quotas.service import QuotaDenied,LOCK_NAMESPACE,PROVIDER_LOCKS
    q=quota;provider=q.policy.provider_id;key=uuid4()
    if operation=='dispatch':q.ledger.reserve(provider,key)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with q.databases.application.connect() as connection:
            transaction=connection.begin()
            connection.execute(text('SELECT pg_advisory_xact_lock(:namespace,:provider)'),
                {'namespace':LOCK_NAMESPACE,'provider':PROVIDER_LOCKS[provider]})
            future=pool.submit(q.ledger.reserve if operation=='reserve' else q.ledger.begin_dispatch,provider,key)
            try:
                deadline=time.monotonic()+8
                with q.databases.migration.begin() as verifier:
                    while not verifier.scalar(text("SELECT EXISTS(SELECT 1 FROM pg_locks WHERE locktype='advisory' AND classid=:namespace AND objid=:provider AND NOT granted)"),{'namespace':LOCK_NAMESPACE,'provider':PROVIDER_LOCKS[provider]}):
                        assert time.monotonic()<deadline,'Quota operation did not wait for its lock'
                        time.sleep(.01)
                    verifier.execute(text("UPDATE stocktracker.provider_quota_windows SET verified_until=clock_timestamp()+interval '100 milliseconds' WHERE id=:id"),{'id':q.window})
                time.sleep(.15)
            finally:transaction.rollback()
        with pytest.raises(QuotaDenied):future.result(timeout=10)


@pytest.mark.parametrize('privilege',['INSERT','UPDATE','REFERENCES'])
def test_column_level_entitlement_write_drift_is_detected_and_rolled_back(databases,privilege):
    from backend.app.database import migrations as m
    with databases.migration.connect() as connection:
        transaction=connection.begin()
        try:
            m.assert_permissions(connection,databases.migration_target)
            connection.execute(text('GRANT '+privilege+' (cap) ON stocktracker.provider_quota_windows TO stocktracker_app'))
            with pytest.raises(m.MigrationSafetyError,match='column-level quota entitlement'):
                m.verify_schema(connection)
        finally:transaction.rollback()
    with databases.application.connect() as connection:assert m.verify_schema(connection)['drift'] is False
