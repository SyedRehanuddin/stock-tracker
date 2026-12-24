"""Synthetic retained attempts only; never alter the real development failure."""
from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select,text,update,func
from sqlalchemy.orm import Session

from backend.app.database import models as db
from backend.app.quotas.controls import ExecutionApproval,ProviderExecutionControl,approve_execution,stop_execution
from backend.app.quotas.models import ProviderQuotaWindow,ProviderQuotaReservation
from backend.app.quotas.service import QuotaDenied
from backend.app.quotas.usd import ClairFreeSingleRequest
from backend.app.real_checks.models import RealCheckJob,RealCheckBeneficiary
from backend.app.real_checks.one_shot import OneShotApproval,authorize_one_shot,expired_unsent_authorization
from backend.app.real_checks.one_shot_models import ClairOneShotAuthorization as Authorization
from backend.app.real_checks.service import JobDenied
from backend.tests.integration.test_clair_free_preflight_postgresql import free_shot,shot,amazon,watch,quota,consent

pytestmark=pytest.mark.db_integration


def age_and_stop(w,job):
    with w.databases.migration.begin() as c:
        window=c.scalar(select(Authorization.window_id).where(Authorization.job_id==job))
        c.execute(text("UPDATE stocktracker.clair_one_shot_authorizations SET approved_at=approved_at-interval '1 hour',expires_at=expires_at-interval '1 hour',consented_at=consented_at-interval '1 hour' WHERE job_id=:job"),{'job':job})
        c.execute(text("UPDATE stocktracker.provider_quota_windows SET starts_at=starts_at-interval '1 hour',ends_at=ends_at-interval '1 hour',verified_at=verified_at-interval '1 hour',verified_until=verified_until-interval '1 hour' WHERE id=:id"),{'id':window})
        c.execute(text("UPDATE stocktracker.real_check_jobs SET created_at=created_at-interval '1 hour' WHERE id=:job"),{'job':job})
        c.execute(text("UPDATE stocktracker.provider_execution_controls SET approved_at=approved_at-interval '1 hour',expires_at=expires_at-interval '1 hour' WHERE provider_id='clair'"))
    stop_execution(w.databases.migration_target,'clair')


def snapshot(w,job):
    with Session(w.databases.application) as s:
        a=s.get(Authorization,job);window=s.get(ProviderQuotaWindow,a.window_id);control=s.get(ProviderExecutionControl,'clair')
        return ({c.name:getattr(a,c.name) for c in a.__table__.columns},
                {c.name:getattr(window,c.name) for c in window.__table__.columns},
                {c.name:getattr(control,c.name) for c in control.__table__.columns})


def fresh(w,old_job,*,expected_revision=None,window_evidence=None):
    with w.databases.application.connect() as c:now=c.scalar(select(func.clock_timestamp()))
    policy=ClairFreeSingleRequest(verified_at=now,expires_at=now+timedelta(minutes=5),
        estimated_remaining_usd='0.99',request_cost_usd='0.0115',evidence_id=window_evidence or uuid4(),
        free_plan_verified=True,no_card_verified=True,exhaustion_stops_verified=True)
    window=w.quota.provision(policy)
    revision=approve_execution(w.databases.migration_target,'clair',ExecutionApproval(window,policy.evidence_id,policy.expires_at,True,True),
        expected_stopped_revision=expected_revision)
    return OneShotApproval(w.watch.users[0],w.sub,w.stream,uuid4(),window,revision,policy.evidence_id,policy.expires_at,
        canceled_predecessor_id=old_job)


def test_owner_cancel_retains_evidence_then_fresh_opt_in_requires_new_consent(free_shot):
    w=free_shot;old=w.approve();age_and_stop(w,old);before=snapshot(w,old)
    assert consent(w,old,enabled=False)['state']=='CANCELED'
    assert snapshot(w,old)==before
    with Session(w.databases.application) as s:
        j=s.get(RealCheckJob,old);assert j.generation==0 and j.finished_at is not None
        assert expired_unsent_authorization(s,j,s.scalar(select(func.clock_timestamp()))) is not None
    new=fresh(w,old,expected_revision=before[2]['revision'])
    with pytest.raises(JobDenied):authorize_one_shot(w.databases.migration_target,replace(new,canceled_predecessor_id=None))
    job=authorize_one_shot(w.databases.migration_target,new)
    assert w.jobs.claim_one_shot(job) is None
    assert consent(w,job)['state']=='CONSENTED'
    assert w.jobs.claim_one_shot(job) is not None
    with Session(w.databases.application) as s:
        old_row=s.get(RealCheckJob,old);new_row=s.get(RealCheckJob,job)
        assert old_row.state=='CANCELED' and old_row.generation==0
        assert new_row.cycle_number==old_row.cycle_number+1 and new_row.request_id!=old_row.request_id
        assert s.get(db.UserSubscription,w.sub).status=='PAUSED'
        assert not s.scalars(select(ProviderQuotaReservation).where(ProviderQuotaReservation.provider_id=='clair')).all()


@pytest.mark.parametrize('fault',['not_expired','consented','generation','reserved','released','uncertain','wrong_mode'])
def test_canceled_is_not_sufficient_to_bypass_prior_evidence(free_shot,fault):
    w=free_shot;old=w.approve()
    if fault=='consented':consent(w,old)
    if fault in {'reserved','released','uncertain'}:
        with Session(w.databases.application) as s:key=s.get(RealCheckJob,old).request_id
        w.quota.ledger.reserve('clair',key)
        if fault=='released':w.quota.ledger.settle('clair',key,'RELEASED',not_sent=True)
        if fault=='uncertain':assert w.quota.ledger.begin_dispatch('clair',key)
    if fault!='not_expired':age_and_stop(w,old)
    else:stop_execution(w.databases.migration_target,'clair')
    assert consent(w,old,enabled=False)['state']=='CANCELED'
    if fault in {'generation','wrong_mode'}:
        with w.databases.migration.begin() as c:
            if fault=='generation':c.execute(update(RealCheckJob).where(RealCheckJob.id==old).values(generation=1))
            else:
                window=c.scalar(select(Authorization.window_id).where(Authorization.job_id==old))
                c.execute(update(ProviderQuotaWindow).where(ProviderQuotaWindow.id==window).values(evidence_mode='EXACT_ACCOUNT'))
    with Session(w.databases.application) as s:
        assert expired_unsent_authorization(s,s.get(RealCheckJob,old),s.scalar(select(func.clock_timestamp()))) is None


@pytest.mark.parametrize('fault',['window','request','evidence','predecessor','owner'])
def test_new_authorization_cannot_reuse_old_bindings_or_evidence(free_shot,fault):
    w=free_shot;old=w.approve();age_and_stop(w,old);old_snapshot=snapshot(w,old);consent(w,old,enabled=False)
    with Session(w.databases.application) as s:old_request=s.get(RealCheckJob,old).request_id
    new=fresh(w,old,expected_revision=old_snapshot[2]['revision'])
    changes={'window':{'window_id':old_snapshot[0]['window_id']},'request':{'request_id':old_request},
        'evidence':{'evidence_id':old_snapshot[0]['evidence_id']},'predecessor':{'canceled_predecessor_id':uuid4()},
        'owner':{'owner_id':w.watch.users[1]}}
    with pytest.raises((JobDenied,QuotaDenied)):authorize_one_shot(w.databases.migration_target,replace(new,**changes[fault]))


def test_a_new_emergency_stop_revision_cannot_be_overwritten_by_stale_review(free_shot):
    w=free_shot;old=w.approve();age_and_stop(w,old);before=snapshot(w,old)
    consent(w,old,enabled=False);stop_execution(w.databases.migration_target,'clair')
    with pytest.raises(QuotaDenied,match='STOP_REVISION'):
        fresh(w,old,expected_revision=before[2]['revision'])
    after=snapshot(w,old)
    assert after[2]['enabled'] is False and after[2]['revision']!=before[2]['revision']
    assert after[:2]==before[:2]


def test_active_control_is_not_a_reviewed_stop_even_with_matching_revision(free_shot):
    w=free_shot;old=w.approve();age_and_stop(w,old);before=snapshot(w,old);consent(w,old,enabled=False)
    new=fresh(w,old,expected_revision=before[2]['revision'])
    with pytest.raises(QuotaDenied,match='NOT_STOPPED'):
        approve_execution(w.databases.migration_target,'clair',ExecutionApproval(new.window_id,uuid4(),new.expires_at,True,True),
            expected_stopped_revision=new.approval_revision)
    with Session(w.databases.application) as s:
        assert s.get(ProviderExecutionControl,'clair').revision==new.approval_revision


def test_owner_cancellation_rolls_back_without_a_false_closed_proof(free_shot,monkeypatch):
    from backend.app.real_checks.provider_execution import ProviderChecks
    w=free_shot;old=w.approve();age_and_stop(w,old);before=snapshot(w,old)
    original=ProviderChecks._terminal
    def fail(job,state,now):
        original(job,state,now);raise RuntimeError('SYNTHETIC_CANCEL_ROLLBACK')
    monkeypatch.setattr(ProviderChecks,'_terminal',staticmethod(fail))
    with pytest.raises(RuntimeError,match='SYNTHETIC_CANCEL_ROLLBACK'):consent(w,old,enabled=False)
    assert snapshot(w,old)==before
    with Session(w.databases.application) as s:
        job=s.get(RealCheckJob,old)
        assert job.state=='READY' and job.finished_at is None
        assert expired_unsent_authorization(s,job,s.scalar(select(func.clock_timestamp()))) is None


def test_concurrent_fresh_authorizations_create_only_one_successor(free_shot):
    from concurrent.futures import ThreadPoolExecutor
    w=free_shot;old=w.approve();age_and_stop(w,old);before=snapshot(w,old);consent(w,old,enabled=False)
    new=fresh(w,old,expected_revision=before[2]['revision'])
    def authorize(_):
        try:return authorize_one_shot(w.databases.migration_target,replace(new,request_id=uuid4()))
        except JobDenied:return None
    with ThreadPoolExecutor(max_workers=2) as pool:jobs=list(pool.map(authorize,range(2)))
    assert sum(j is not None for j in jobs)==1
    with Session(w.databases.application) as s:
        assert s.scalar(select(func.count()).select_from(RealCheckJob).where(RealCheckJob.stream_id==w.stream))==2
        assert s.get(RealCheckJob,old).state=='CANCELED' and s.get(RealCheckJob,old).generation==0
