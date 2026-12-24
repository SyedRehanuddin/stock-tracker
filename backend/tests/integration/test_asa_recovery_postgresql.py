"""One synthetic ASA successor only; retained development evidence is never used."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import select, func, update
from sqlalchemy.orm import Session

from backend.app.database import models as db
from backend.app.quotas.asa_snapshot import ASAFreeCreditSnapshot
from backend.app.quotas.controls import ExecutionApproval, ProviderExecutionControl as C, approve_execution, stop_execution
from backend.app.quotas.models import ProviderQuotaWindow as W, ProviderQuotaReservation as R
from backend.app.quotas.service import QuotaDenied
from backend.app.real_checks.asa_one_shot import expired_asa_predecessor, authorize_asa
from backend.app.real_checks.models import RealCheckJob as J, RealCheckBeneficiary as B
from backend.app.real_checks.one_shot import OneShotApproval
from backend.app.real_checks.one_shot_models import ClairOneShotAuthorization as A
from backend.app.real_checks.service import JobDenied
from backend.tests.integration.test_asa_native_postgresql import asa, run, raw
from backend.tests.integration.test_amazon_onboarding_postgresql import amazon
from backend.tests.integration.test_watchlist_postgresql import watch
from backend.tests.integration.test_provider_quotas_postgresql import quota
from backend.tests.integration.test_recurring_checks_postgresql import local_database_only, attempts

pytestmark=pytest.mark.db_integration
PROVIDER='amazon-scraper-api'


@pytest.fixture
def recovery(asa):
    w=asa;old=w.approve();w.consent(old)
    with w.databases.application.connect() as c:now=c.scalar(select(func.clock_timestamp()))
    start=now-timedelta(minutes=10);end=start+timedelta(minutes=5)
    # Only this fixture's test-database records are backdated. No operational
    # helper can mutate authorization, consent or quota evidence this way.
    with w.databases.migration.begin() as c:
        c.execute(update(W).where(W.id==w.quota.window).values(evidence_mode='ASA_FREE_SNAPSHOT',
            starts_at=start,verified_at=start,ends_at=end,verified_until=end,verified_remaining=4990))
        c.execute(update(A).where(A.job_id==old).values(approved_at=start+timedelta(seconds=2),
            expires_at=end,consented_at=start+timedelta(seconds=3)))
        c.execute(update(J).where(J.id==old).values(created_at=start+timedelta(seconds=2)))
        c.execute(update(C).where(C.provider_id==PROVIDER).values(approved_at=start+timedelta(seconds=1),expires_at=end))
    stop_execution(w.databases.migration_target,PROVIDER)
    with Session(w.databases.application) as s:
        stopped=s.get(C,PROVIDER).revision
        old_auth=dict(s.execute(select(A.__table__).where(A.job_id==old)).mappings().one())
        old_window=dict(s.execute(select(W.__table__).where(W.id==w.quota.window)).mappings().one())
    def fresh(*,close=True,approve=True):
        if close:w.consent(old,enabled=False)
        with w.databases.application.connect() as c:now=c.scalar(select(func.clock_timestamp()))
        policy=ASAFreeCreditSnapshot(verified_at=now,expires_at=now+timedelta(minutes=5),
            free_grant=5000,available_credits=4990,evidence_id=uuid4(),free_plan_verified=True,
            free_credits_verified=True,paid_spend_blocked=True,exhaustion_rejects_verified=True,
            source_use_verified=True,exclusive_account_verified=True)
        window=w.quota.provision(policy)
        revision=approve_execution(w.databases.migration_target,PROVIDER,
            ExecutionApproval(window,uuid4(),policy.expires_at,True,True),
            expected_stopped_revision=stopped) if approve else uuid4()
        approval=OneShotApproval(w.watch.users[0],w.sub,w.stream,uuid4(),window,revision,uuid4(),
            policy.expires_at,canceled_predecessor_id=old)
        return approval
    return SimpleNamespace(w=w,old=old,old_auth=old_auth,old_window=old_window,stopped=stopped,fresh=fresh)


def proof(r,*,pending=False):
    with Session(r.w.databases.application) as s:
        return expired_asa_predecessor(s,r.old,s.scalar(select(func.clock_timestamp())),pending=pending)


def test_owner_cancellation_retains_consent_and_allows_one_fresh_synthetic_attempt(recovery):
    r=recovery;w=r.w
    assert proof(r,pending=True) and proof(r) is None
    a=r.fresh();job=authorize_asa(w.databases.migration_target,a)
    assert w.jobs.claim_one_shot(job) is None
    w.consent(job);claim=w.jobs.claim_one_shot(job)
    assert claim and run(w,claim,raw(w)).status=='PERSISTED'
    assert run(w,claim,raw(w)).status=='NOT_DISPATCHED'
    with Session(w.databases.application) as s:
        assert s.get(J,r.old).state=='CANCELED' and s.get(J,r.old).generation==0
        assert s.get(J,job).cycle_number==2
        assert dict(s.execute(select(A.__table__).where(A.job_id==r.old)).mappings().one())==r.old_auth
        assert dict(s.execute(select(W.__table__).where(W.id==w.quota.window)).mappings().one())==r.old_window
        debit=s.scalar(select(R).where(R.request_id==a.request_id))
        assert debit.state=='CHARGED' and debit.units==5 and debit.window_id==a.window_id
        assert s.get(db.UserSubscription,w.sub).status=='PAUSED'
        assert s.get(db.UserSubscription,w.sub).next_check_at==w.due
        assert s.scalar(select(func.count()).select_from(db.NotificationOutbox))==0
    assert len(attempts(w))==1
    with pytest.raises(JobDenied):authorize_asa(w.databases.migration_target,replace(a,request_id=uuid4(),evidence_id=uuid4()))


def test_ready_predecessor_cannot_be_recovered_without_owner_cancellation(recovery):
    r=recovery;a=r.fresh(close=False)
    with pytest.raises(JobDenied,match='PREDECESSOR'):authorize_asa(r.w.databases.migration_target,a)
    with Session(r.w.databases.application) as s:
        assert s.get(J,r.old).state=='READY' and s.get(A,r.old).consented_at==r.old_auth['consented_at']


@pytest.mark.parametrize('field',['request_id','window_id','evidence_id','approval_revision','owner_id','subscription_id','stream_id'])
def test_recovery_rejects_reused_or_foreign_bindings(recovery,field):
    r=recovery;a=r.fresh()
    values={'request_id':None,'window_id':r.w.quota.window,'evidence_id':r.old_auth['evidence_id'],
        'approval_revision':r.old_auth['approval_revision'],'owner_id':r.w.watch.users[1],
        'subscription_id':uuid4(),'stream_id':uuid4()}
    with Session(r.w.databases.application) as s:values['request_id']=s.get(J,r.old).request_id
    with pytest.raises((JobDenied,ValueError,QuotaDenied)):
        authorize_asa(r.w.databases.migration_target,replace(a,**{field:values[field]}))


@pytest.mark.parametrize('state',['RESERVED','RELEASED','CHARGED','UNCERTAIN'])
def test_any_prior_billing_including_released_refuses_proof(recovery,state):
    r=recovery;r.w.consent(r.old,enabled=False)
    now=r.old_auth['approved_at']
    with r.w.databases.migration.begin() as c:
        c.execute(R.__table__.insert().values(id=uuid4(),window_id=r.w.quota.window,
            provider_id=PROVIDER,request_id=uuid4(),units=5,billing_unit='LEGACY_UNITS',state=state,
            created_at=now,dispatched_at=now if state in {'CHARGED','UNCERTAIN'} else None,
            settled_at=now if state!='RESERVED' else None))
    assert proof(r) is None


@pytest.mark.parametrize('change',['generation','claim','intent','beneficiary','unconsented','unexpired','finish_before_expiry','future_finish','wrong_mode','extra_job','extra_window'])
def test_ambiguous_or_unsafe_history_refuses_recovery(recovery,change):
    r=recovery;w=r.w;w.consent(r.old,enabled=False)
    with w.databases.migration.begin() as c:
        if change=='generation':c.execute(update(J).where(J.id==r.old).values(generation=1))
        elif change=='claim':
            # Terminal rows cannot retain claim tokens: the schema itself denies
            # this evidence. Generation rejection covers legitimately closed leases.
            from sqlalchemy.exc import IntegrityError
            with pytest.raises(IntegrityError):c.execute(update(J).where(J.id==r.old).values(claim_digest='f'*64))
            return
        elif change=='intent':c.execute(update(J).where(J.id==r.old).values(dispatch_intent_at=r.old_auth['approved_at']))
        elif change=='beneficiary':c.execute(B.__table__.insert().values(job_id=r.old,generation=1,
            subscription_id=w.sub,user_id=w.watch.users[0],subscription_updated_at=r.old_auth['subscription_updated_at']))
        elif change=='unconsented':c.execute(update(A).where(A.job_id==r.old).values(consented_at=None))
        elif change=='unexpired':
            now=c.scalar(select(func.clock_timestamp()))
            c.execute(update(A).where(A.job_id==r.old).values(approved_at=now,consented_at=now,
                expires_at=now+timedelta(minutes=1)))
        elif change=='finish_before_expiry':c.execute(update(J).where(J.id==r.old).values(finished_at=r.old_auth['consented_at']))
        elif change=='future_finish':c.execute(update(J).where(J.id==r.old).values(finished_at=func.clock_timestamp()+timedelta(hours=1)))
        elif change=='wrong_mode':c.execute(update(W).where(W.id==w.quota.window).values(evidence_mode='EXACT_ACCOUNT'))
        elif change=='extra_job':c.execute(J.__table__.insert().values(id=uuid4(),stream_id=w.stream,
            request_id=uuid4(),cycle_number=2,kind='PROVIDER_EXECUTION',source_origin='OFFLINE_FIXTURE',state='CANCELED',
            generation=0,created_at=r.old_auth['approved_at'],finished_at=r.old_auth['expires_at']))
        else:
            values=dict(r.old_window);values.update(id=uuid4(),evidence_id=uuid4(),
                starts_at=r.old_window['starts_at']-timedelta(hours=1),
                verified_at=r.old_window['verified_at']-timedelta(hours=1),
                ends_at=r.old_window['ends_at']-timedelta(hours=1),
                verified_until=r.old_window['verified_until']-timedelta(hours=1))
            c.execute(W.__table__.insert().values(**values));w.quota.windows.append(values['id'])
    assert proof(r) is None


def test_stop_revision_cannot_be_silently_cleared_or_stale_reauthorized(recovery):
    r=recovery;a=r.fresh(approve=False)
    stop_execution(r.w.databases.migration_target,PROVIDER)
    with pytest.raises(QuotaDenied,match='STOP_REVISION'):
        approve_execution(r.w.databases.migration_target,PROVIDER,
            ExecutionApproval(a.window_id,uuid4(),a.expires_at,True,True),expected_stopped_revision=r.stopped)
    with pytest.raises(QuotaDenied):authorize_asa(r.w.databases.migration_target,a)
    with Session(r.w.databases.application) as s:assert not s.get(C,PROVIDER).enabled


def test_concurrent_successor_admission_creates_exactly_one_new_identity(recovery):
    r=recovery;a=r.fresh()
    def admit(_):
        try:return authorize_asa(r.w.databases.migration_target,replace(a,request_id=uuid4(),evidence_id=uuid4()))
        except JobDenied:return None
    with ThreadPoolExecutor(max_workers=4) as pool:results=list(pool.map(admit,range(6)))
    assert sum(value is not None for value in results)==1
    with Session(r.w.databases.application) as s:
        rows=s.scalars(select(J).where(J.stream_id==r.w.stream).order_by(J.cycle_number)).all()
        assert [j.cycle_number for j in rows]==[1,2]
        assert rows[1].generation==0 and s.get(A,rows[1].id).consented_at is None


def test_owner_https_csrf_cancellation_preserves_old_evidence(recovery):
    import secrets
    from fastapi.testclient import TestClient
    from backend.app.main import create_app
    from backend.app.auth.config import AuthSettings
    from backend.app.browser.config import BrowserSettings
    from backend.app.browser.security import SESSION_COOKIE
    r=recovery;w=r.w;origin='https://localhost:8444'
    app=create_app(database_settings=w.databases.app_target.settings,auth_settings=AuthSettings(),
        browser_settings=BrowserSettings(origin,secrets.token_bytes(64)),tracking_preview=True,asa_private=True)
    path=f'/api/watchlist/{w.sub}/asa-private/consent';body={'job_id':str(r.old)}
    with TestClient(app,base_url=origin,client=('127.0.0.1',50000)) as client:
        client.cookies.set(SESSION_COOKIE,w.watch.tokens[0])
        assert client.request('DELETE',path,json=body,headers={'Origin':origin}).status_code==403
        csrf=client.get('/api/browser/auth/csrf',headers={'Origin':origin,'X-StockTracker-CSRF':'bootstrap'}).json()['csrf_token']
        headers={'Origin':origin,'X-CSRF-Token':csrf}
        client.cookies.set(SESSION_COOKIE,w.watch.tokens[1])
        foreign=client.get('/api/browser/auth/csrf',headers={'Origin':origin,'X-StockTracker-CSRF':'bootstrap'}).json()['csrf_token']
        assert client.request('DELETE',path,json=body,headers={'Origin':origin,'X-CSRF-Token':foreign}).status_code==404
        client.cookies.set(SESSION_COOKIE,w.watch.tokens[0])
        assert client.request('DELETE',path,json=body,headers={'Origin':'https://evil.invalid','X-CSRF-Token':csrf}).status_code==403
        assert client.request('DELETE',path,json=body,headers=headers).json()['state']=='CANCELED'
        assert client.request('DELETE',path,json=body,headers=headers).json()['state']=='CANCELED'
    with Session(w.databases.application) as s:
        assert s.get(A,r.old).consented_at==r.old_auth['consented_at']
        assert not s.get(C,PROVIDER).enabled
    assert proof(r)


def test_owner_cancellation_rollback_does_not_create_recovery_eligibility(recovery,monkeypatch):
    from backend.app.real_checks.asa_execution import ASAChecks
    r=recovery;original=ASAChecks._terminal
    def fail(job,state,now):
        original(job,state,now)
        raise RuntimeError('SYNTHETIC_ASA_CANCEL_ROLLBACK')
    monkeypatch.setattr(ASAChecks,'_terminal',staticmethod(fail))
    with pytest.raises(RuntimeError,match='SYNTHETIC_ASA_CANCEL_ROLLBACK'):r.w.consent(r.old,enabled=False)
    assert proof(r,pending=True) and proof(r) is None
    with Session(r.w.databases.application) as s:
        assert s.get(J,r.old).state=='READY' and s.get(J,r.old).finished_at is None
        assert s.get(A,r.old).consented_at==r.old_auth['consented_at']


def test_unlinked_asa_observation_blocks_recovery(recovery):
    from backend.app.observations.tracking import save_observation,_context
    from backend.app.providers import ProductIdentity,ComparisonContext
    from backend.tests.integration.test_tracking_postgresql import evidence
    r=recovery;r.w.consent(r.old,enabled=False)
    with Session(r.w.databases.application) as s,s.begin():
        stream=s.get(db.ObservationStream,r.w.stream);product=s.get(db.Product,stream.product_id)
        context=_context(product)
        row=save_observation(s,product.id,evidence(provider=PROVIDER,baseline=stream.baseline_version,
            identity=ProductIdentity('amazon-in','B0GQTSHLLR'),context=context,
            comparison=ComparisonContext(PROVIDER,context.tracking,None,stream.baseline_version)))
        assert row.real_job_id is None
    assert proof(r) is None


@pytest.mark.parametrize('offset,allowed',[(-1,False),(0,True),(1,True)])
def test_pending_proof_has_exact_expiry_boundary(recovery,offset,allowed):
    r=recovery
    with Session(r.w.databases.application) as s:
        result=expired_asa_predecessor(s,r.old,r.old_auth['expires_at']+timedelta(microseconds=offset),pending=True)
        assert (result is not None)==allowed


def test_helper_requires_exact_review_and_owner_cancellation_before_key_access(recovery,monkeypatch):
    from tools import asa_first_request as helper
    r=recovery;w=r.w
    monkeypatch.setattr(helper,'REVIEWED_PREDECESSOR',r.old)
    monkeypatch.setattr(helper.getpass,'getpass',lambda *args:pytest.fail('Preflight read a key'))
    args=SimpleNamespace(owner=w.watch.users[0],subscription=w.sub,stream=w.stream,
        asin='B0GQTSHLLR',recover_predecessor=r.old)
    with pytest.raises(helper.Stop):helper.preflight(w.databases.app_target,args)
    w.consent(r.old,enabled=False)
    assert helper.preflight(w.databases.app_target,args)==(r.old,r.stopped)
    with pytest.raises(helper.Stop):helper.preflight(w.databases.app_target,replace_args(args,recover_predecessor=uuid4()))
    with pytest.raises(helper.Stop):helper.preflight(w.databases.app_target,replace_args(args,recover_predecessor=None))


def replace_args(args,**changes):return SimpleNamespace(**(vars(args)|changes))


def test_concurrent_stop_revision_reauthorization_accepts_only_one_operator(recovery):
    r=recovery;a=r.fresh(approve=False)
    def approve(_):
        try:return approve_execution(r.w.databases.migration_target,PROVIDER,
            ExecutionApproval(a.window_id,uuid4(),a.expires_at,True,True),expected_stopped_revision=r.stopped)
        except QuotaDenied:return None
    with ThreadPoolExecutor(max_workers=4) as pool:results=list(pool.map(approve,range(6)))
    assert sum(value is not None for value in results)==1


def test_successor_insert_rollback_retains_canceled_predecessor_without_debit(recovery):
    from sqlalchemy import event
    r=recovery;a=r.fresh()
    def fail(session,*args):
        if any(isinstance(row,J) and row.cycle_number==2 for row in session.new):
            raise RuntimeError('SYNTHETIC_ASA_ADMISSION_ROLLBACK')
    event.listen(Session,'before_flush',fail)
    try:
        with pytest.raises(RuntimeError,match='SYNTHETIC_ASA_ADMISSION_ROLLBACK'):
            authorize_asa(r.w.databases.migration_target,a)
    finally:event.remove(Session,'before_flush',fail)
    with Session(r.w.databases.application) as s:
        assert s.scalar(select(func.count()).select_from(J).where(J.stream_id==r.w.stream))==1
        assert s.get(J,r.old).state=='CANCELED'
        assert s.get(A,r.old).consented_at==r.old_auth['consented_at']
        assert s.scalar(select(func.count()).select_from(R).where(R.provider_id==PROVIDER))==0


def test_window_reviewed_before_owner_cancellation_cannot_fund_successor(recovery):
    r=recovery;a=r.fresh(close=False)
    r.w.consent(r.old,enabled=False)
    with pytest.raises(JobDenied,match='FRESH_MATCHING'):authorize_asa(r.w.databases.migration_target,a)


def test_even_unused_second_authorization_cannot_enable_a_third_attempt(recovery):
    r=recovery;a=r.fresh();job=authorize_asa(r.w.databases.migration_target,a)
    r.w.consent(job);r.w.consent(job,enabled=False)
    with pytest.raises(JobDenied,match='PREDECESSOR'):
        authorize_asa(r.w.databases.migration_target,replace(a,request_id=uuid4(),evidence_id=uuid4(),canceled_predecessor_id=job))
    with pytest.raises(JobDenied,match='PREDECESSOR'):
        authorize_asa(r.w.databases.migration_target,replace(a,request_id=uuid4(),evidence_id=uuid4()))
