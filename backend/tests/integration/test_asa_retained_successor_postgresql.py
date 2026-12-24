"""Synthetic retained-uncertainty successor; guarded test database only."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import select, func, update, delete, text
from sqlalchemy.orm import Session

from backend.app.database import models as db
from backend.app.database.base import UTCDateTime
from backend.app.quotas.asa_snapshot import ASARetainedDebitSnapshot, ASAFreeCreditSnapshot
from backend.app.quotas.controls import ProviderExecutionControl as C,ExecutionApproval,approve_execution,stop_execution
from backend.app.quotas.models import ProviderQuotaWindow as W,ProviderQuotaReservation as R
from backend.app.quotas.service import QuotaDenied
from backend.app.real_checks.asa_one_shot import authorize_asa
from backend.app.real_checks.asa_successor import retained_asa_debit,ASARetainedDebitApproval
from backend.app.real_checks.models import RealCheckJob as J,RealCheckBeneficiary as B
from backend.app.real_checks.one_shot_models import ClairOneShotAuthorization as A
from backend.app.real_checks.service import JobDenied
from backend.tests.integration.test_asa_recovery_postgresql import recovery
from backend.tests.integration.test_asa_native_postgresql import asa,run,raw
from backend.tests.integration.test_amazon_onboarding_postgresql import amazon
from backend.tests.integration.test_watchlist_postgresql import watch
from backend.tests.integration.test_provider_quotas_postgresql import quota
from backend.tests.integration.test_recurring_checks_postgresql import local_database_only,attempts

pytestmark=pytest.mark.db_integration
PROVIDER='amazon-scraper-api'


@pytest.fixture
def uncertain(recovery):
    r=recovery;w=r.w;a=r.fresh();old=authorize_asa(w.databases.migration_target,a)
    w.consent(old);claim=w.jobs.claim_one_shot(old)
    assert run(w,claim,raw(w,cost=None)).status=='PERSISTED'
    # Backdate this fixture's synthetic history as one coherent timeline.
    # No production path edits retained timestamps or billing decisions.
    with w.databases.migration.begin() as c:
        for table,condition in [(W,W.provider_id==PROVIDER),(J,J.stream_id==w.stream),
                (A,A.job_id.in_(select(J.id).where(J.stream_id==w.stream))),
                (R,R.provider_id==PROVIDER),(db.StockCheckAttempt,db.StockCheckAttempt.stream_id==w.stream)]:
            values={col.name:col-text("interval '15 minutes'") for col in table.__table__.c
                if isinstance(col.type,UTCDateTime) and col.name not in {'subscription_updated_at','settings_updated_at'}}
            c.execute(update(table).where(condition).values(**values))
    stop_execution(w.databases.migration_target,PROVIDER)
    with Session(w.databases.application) as s:
        debit=s.scalar(select(R).where(R.request_id==a.request_id));stopped=s.get(C,PROVIDER).revision
        retained={t.__tablename__:[dict(v) for v in s.execute(select(t.__table__)).mappings()]
            for t in (W,J,A,R,db.StockCheckAttempt,B)}
        debit_id=debit.id
    new_windows=[]
    def fresh(*,approve=True,**changes):
        with w.databases.application.connect() as c:now=c.scalar(select(func.clock_timestamp()))
        policy=ASARetainedDebitSnapshot(verified_at=now,expires_at=now+timedelta(minutes=5),
            free_grant=5000,available_credits=4985,evidence_id=uuid4(),free_plan_verified=True,
            free_credits_verified=True,paid_spend_blocked=True,exhaustion_rejects_verified=True,
            source_use_verified=True,exclusive_account_verified=True,retained_job_id=old,
            retained_debit_id=debit_id,stopped_revision=stopped,**changes)
        window=w.quota.provision(policy);new_windows.append(window)
        revision=approve_execution(w.databases.migration_target,PROVIDER,
            ExecutionApproval(window,uuid4(),policy.expires_at,True,True),expected_stopped_revision=stopped) if approve else uuid4()
        return ASARetainedDebitApproval(owner_id=w.watch.users[0],subscription_id=w.sub,stream_id=w.stream,
            request_id=uuid4(),window_id=window,approval_revision=revision,evidence_id=uuid4(),
            expires_at=policy.expires_at,retained_job_id=old)
    try:yield SimpleNamespace(w=w,old=old,first=r.old,debit=debit_id,stopped=stopped,fresh=fresh,retained=retained)
    finally:
        # Delete only this fixture's new bindings before existing fixture teardown.
        with w.databases.migration.begin() as c:
            c.execute(delete(C).where(C.window_id.in_(new_windows)))
            c.execute(delete(A).where(A.window_id.in_(new_windows)))
            c.execute(delete(R).where(R.window_id.in_(new_windows)))
            c.execute(delete(W).where(W.id.in_(new_windows)))
        for window in new_windows:w.quota.windows.remove(window)


def proof(r,**kwargs):
    with Session(r.w.databases.application) as s:
        return retained_asa_debit(s,r.old,r.debit,s.scalar(select(func.clock_timestamp())),**kwargs)


def unchanged(r):
    with Session(r.w.databases.application) as s:
        for t in (W,J,A,R,db.StockCheckAttempt,B):
            keys=[col.name for col in t.__table__.primary_key]
            for before in r.retained[t.__tablename__]:
                conditions=[getattr(t,k)==before[k] for k in keys]
                after=dict(s.execute(select(t.__table__).where(*conditions)).mappings().one())
                assert after==before


def test_one_new_attempt_preserves_uncertain_debit_and_unknown_history(uncertain):
    r=uncertain;w=r.w;assert proof(r)
    a=r.fresh();job=authorize_asa(w.databases.migration_target,a)
    assert w.jobs.claim_one_shot(job) is None
    w.consent(job);claim=w.jobs.claim_one_shot(job)
    assert claim and run(w,claim,raw(w)).status=='PERSISTED'
    assert run(w,claim,raw(w)).status=='NOT_DISPATCHED'
    with Session(w.databases.application) as s:
        assert s.get(J,r.old).state=='RECONCILE' and s.get(R,r.debit).state=='UNCERTAIN'
        assert s.get(J,job).cycle_number==3 and s.get(J,job).asa_successor_of==r.old
        new=s.scalar(select(R).where(R.request_id==a.request_id))
        assert new.state=='CHARGED' and new.units==5 and new.id!=r.debit
        assert s.get(db.UserSubscription,w.sub).status=='PAUSED'
        assert s.get(db.UserSubscription,w.sub).next_check_at==w.due
        assert s.scalar(select(func.count()).select_from(db.NotificationOutbox))==0
        assert s.scalar(select(func.count()).select_from(db.StockEvent))==0
    assert len(attempts(w))==2
    unchanged(r)


def test_ordinary_snapshot_and_admission_still_refuse_uncertain_history(uncertain):
    r=uncertain
    with r.w.databases.application.connect() as c:now=c.scalar(select(func.clock_timestamp()))
    p=ASAFreeCreditSnapshot(verified_at=now,expires_at=now+timedelta(minutes=5),free_grant=5000,
        available_credits=4985,evidence_id=uuid4(),free_plan_verified=True,free_credits_verified=True,
        paid_spend_blocked=True,exhaustion_rejects_verified=True,source_use_verified=True,exclusive_account_verified=True)
    with pytest.raises(QuotaDenied,match='UNCERTAIN'):r.w.quota.provision(p)
    unchanged(r)


@pytest.mark.parametrize('change',['charged','released','extra_debit','extra_job','missing_observation',
    'available_observation','wrong_provider','wrong_units','active_claim','unexpired','unconsented','extra_beneficiary'])
def test_ambiguous_or_changed_evidence_refuses_new_window(uncertain,change):
    r=uncertain;w=r.w
    with w.databases.migration.begin() as c:
        if change in {'charged','released'}:
            values={'state':change.upper()}
            if change=='released':values['dispatched_at']=None
            c.execute(update(R).where(R.id==r.debit).values(**values))
        elif change=='extra_debit':
            c.execute(R.__table__.insert().values(id=uuid4(),window_id=w.quota.window,request_id=uuid4(),
                provider_id=PROVIDER,units=5,billing_unit='LEGACY_UNITS',state='RESERVED',created_at=func.clock_timestamp()))
        elif change=='extra_job':
            c.execute(J.__table__.insert().values(id=uuid4(),stream_id=w.stream,cycle_number=3,
                kind='PROVIDER_EXECUTION',state='CANCELED',request_id=uuid4(),created_at=func.clock_timestamp(),finished_at=func.clock_timestamp()))
        elif change=='missing_observation':c.execute(delete(db.StockCheckAttempt).where(db.StockCheckAttempt.real_job_id==r.old))
        elif change=='available_observation':c.execute(update(db.StockCheckAttempt).where(db.StockCheckAttempt.real_job_id==r.old).values(error_code='TIMEOUT'))
        elif change=='wrong_provider':c.execute(update(W).where(W.id==w.quota.window).values(evidence_mode='EXACT_ACCOUNT'))
        elif change=='wrong_units':c.execute(update(J).where(J.id==r.old).values(generation=2))
        elif change=='active_claim':c.execute(update(J).where(J.id==r.old).values(state='INTENT',finished_at=None,
            claim_digest='f'*64,claimed_at=func.clock_timestamp(),lease_expires_at=func.clock_timestamp()+timedelta(seconds=90),dispatch_intent_at=func.clock_timestamp()))
        elif change=='unexpired':c.execute(update(A).where(A.job_id==r.old).values(approved_at=func.clock_timestamp(),
            consented_at=func.clock_timestamp(),expires_at=func.clock_timestamp()+timedelta(minutes=1)))
        elif change=='unconsented':c.execute(update(A).where(A.job_id==r.old).values(consented_at=None))
        else:c.execute(B.__table__.insert().values(job_id=r.old,generation=2,user_id=w.watch.users[0],
            subscription_id=w.sub,subscription_updated_at=func.clock_timestamp()))
    assert proof(r) is None
    with pytest.raises(QuotaDenied):r.fresh()


def test_exact_stop_revision_is_mandatory_and_later_stop_cannot_be_overwritten(uncertain):
    r=uncertain;a=r.fresh(approve=False)
    approval=ExecutionApproval(a.window_id,uuid4(),a.expires_at,True,True)
    with pytest.raises(QuotaDenied,match='EXACT_STOP'):approve_execution(r.w.databases.migration_target,PROVIDER,approval)
    stop_execution(r.w.databases.migration_target,PROVIDER)
    with pytest.raises(QuotaDenied,match='STOP_REVISION'):approve_execution(r.w.databases.migration_target,PROVIDER,approval,expected_stopped_revision=r.stopped)
    with Session(r.w.databases.application) as s:assert not s.get(C,PROVIDER).enabled


@pytest.mark.parametrize('field',['owner_id','subscription_id','stream_id','request_id','evidence_id','approval_revision','retained_job_id'])
def test_successor_rejects_foreign_or_reused_identities(uncertain,field):
    r=uncertain;a=r.fresh()
    with Session(r.w.databases.application) as s:
        old=s.get(J,r.old);auth=s.get(A,r.old)
        values={'owner_id':r.w.watch.users[1],'subscription_id':uuid4(),'stream_id':uuid4(),
            'request_id':old.request_id,'evidence_id':auth.evidence_id,'approval_revision':auth.approval_revision,
            'retained_job_id':r.first}
    with pytest.raises((JobDenied,QuotaDenied,ValueError)):authorize_asa(r.w.databases.migration_target,replace(a,**{field:values[field]}))


def test_concurrent_admission_creates_one_successor_only(uncertain):
    r=uncertain;a=r.fresh()
    def admit(_):
        try:return authorize_asa(r.w.databases.migration_target,replace(a,request_id=uuid4(),evidence_id=uuid4()))
        except JobDenied:return None
    with ThreadPoolExecutor(max_workers=4) as pool:results=list(pool.map(admit,range(6)))
    assert sum(v is not None for v in results)==1
    unchanged(r)


def test_new_uncertainty_cannot_enable_another_attempt_or_window(uncertain):
    r=uncertain;a=r.fresh();job=authorize_asa(r.w.databases.migration_target,a)
    r.w.consent(job);claim=r.w.jobs.claim_one_shot(job)
    assert run(r.w,claim,raw(r.w,cost=None)).status=='PERSISTED'
    with pytest.raises((JobDenied,QuotaDenied)):r.fresh()
    with pytest.raises(JobDenied):authorize_asa(r.w.databases.migration_target,replace(a,request_id=uuid4(),evidence_id=uuid4()))
    with Session(r.w.databases.application) as s:
        assert s.get(R,r.debit).state=='UNCERTAIN'
        assert s.get(J,job).state=='RECONCILE'
    unchanged(r)


def test_concurrent_window_provisioning_consumes_the_single_successor_slot(uncertain):
    r=uncertain
    def provision(_):
        try:return r.fresh(approve=False)
        except QuotaDenied:return None
    with ThreadPoolExecutor(max_workers=4) as pool:results=list(pool.map(provision,range(6)))
    assert sum(v is not None for v in results)==1
    unchanged(r)


def test_concurrent_claims_and_dispatches_cannot_spend_twice(uncertain):
    r=uncertain;a=r.fresh();job=authorize_asa(r.w.databases.migration_target,a)
    r.w.consent(job)
    with ThreadPoolExecutor(max_workers=4) as pool:claims=list(pool.map(lambda _:r.w.jobs.claim_one_shot(job),range(6)))
    assert sum(c is not None for c in claims)==1
    claim=next(c for c in claims if c)
    def execute(_):return run(r.w,claim,raw(r.w)).status
    with ThreadPoolExecutor(max_workers=2) as pool:outcomes=list(pool.map(execute,range(2)))
    assert outcomes.count('PERSISTED')==1
    with Session(r.w.databases.application) as s:
        assert s.scalar(select(func.count()).select_from(R).where(R.window_id==a.window_id))==1
    unchanged(r)


def test_preflight_remains_read_only_and_stops_on_extra_history(uncertain,monkeypatch):
    from tools import asa_first_request as helper
    r=uncertain;w=r.w
    monkeypatch.setattr(helper,'RETAINED_UNCERTAIN_JOB',r.old)
    monkeypatch.setattr(helper.getpass,'getpass',lambda *args:pytest.fail('Read-only preflight accessed key'))
    args=SimpleNamespace(owner=w.watch.users[0],subscription=w.sub,stream=w.stream,asin='B0GQTSHLLR',
        retain_uncertain_job=r.old,recover_predecessor=None)
    assert helper.preflight(w.databases.app_target,args)==(r.old,r.stopped)
    r.fresh(approve=False)
    with pytest.raises(helper.Stop):helper.preflight(w.databases.app_target,args)
    unchanged(r)


def test_cancellation_keeps_new_window_used_and_old_hold_untouched(uncertain):
    r=uncertain;a=r.fresh();job=authorize_asa(r.w.databases.migration_target,a)
    r.w.consent(job);r.w.consent(job,enabled=False)
    assert r.w.jobs.claim_one_shot(job) is None
    with pytest.raises(JobDenied):authorize_asa(r.w.databases.migration_target,replace(a,request_id=uuid4(),evidence_id=uuid4()))
    with pytest.raises(QuotaDenied):r.fresh()
    unchanged(r)


def test_reservation_rollback_does_not_touch_historical_debit(uncertain):
    from sqlalchemy import event
    r=uncertain;a=r.fresh();job=authorize_asa(r.w.databases.migration_target,a)
    def fail(session,*args):
        if any(isinstance(v,R) and v.window_id==a.window_id for v in session.new):
            raise RuntimeError('SYNTHETIC_SUCCESSOR_ROLLBACK')
    event.listen(Session,'before_flush',fail)
    try:
        with pytest.raises(RuntimeError,match='SYNTHETIC_SUCCESSOR_ROLLBACK'):
            r.w.quota.ledger.reserve(PROVIDER,a.request_id)
    finally:event.remove(Session,'before_flush',fail)
    with Session(r.w.databases.application) as s:
        assert s.scalar(select(R.id).where(R.window_id==a.window_id)) is None
    unchanged(r)
