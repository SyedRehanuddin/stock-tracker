"""One explicitly reviewed ASA request. preflight/inspect SELECT only; prepare can send once.

Not run by the website, imports or workers. Never put a key in command arguments.
"""
import argparse
import asyncio
from datetime import timedelta, timezone
import getpass
from pathlib import Path
import sys
from uuid import UUID, uuid4
import warnings

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from sqlalchemy import select, func
from backend.app.database import models as db
from backend.app.quotas.controls import ExecutionApproval, ProviderExecutionControl, approve_execution, stop_execution
from backend.app.quotas.asa_snapshot import ASAFreeCreditSnapshot,ASARetainedDebitSnapshot
from backend.app.quotas.models import ProviderQuotaWindow, ProviderQuotaReservation
from backend.app.quotas.service import provision_window
from backend.app.providers.amazon.asa_native import ASAOperatorCredential
from backend.app.providers.amazon.response_diagnostics import safe_asa_response_detail
from backend.app.real_checks.asa_execution import ASAChecks, ASAExecutor
from backend.app.real_checks.asa_one_shot import PROVIDER, BASELINE, authorize_asa, expired_asa_predecessor
from backend.app.real_checks.models import RealCheckJob
from backend.app.real_checks.one_shot import OneShotApproval
from backend.app.real_checks.asa_successor import retained_asa_debit,ASARetainedDebitApproval
from backend.app.real_checks.one_shot_models import ClairOneShotAuthorization as Authorization
from tools.clair_first_request import SafeParser, Stop, targets, readonly, require, confirm

REVIEWED_PREDECESSOR=UUID('9e6a9f33-6e0c-43e2-bb47-d7ff32ba04c3')
RETAINED_UNCERTAIN_JOB=UUID('2f8fdd95-5f70-401f-abab-a4bd2acd4809')
IST=timezone(timedelta(hours=5,minutes=30))


def owned(session,args):
    stream,product=ASAChecks._stream(session,args.stream)
    sub=session.get(db.UserSubscription,args.subscription);owner=session.get(db.User,args.owner)
    settings=session.get(db.UserSettings,args.owner)
    require(sub is not None and owner is not None and owner.status=='ACTIVE'
        and sub.user_id==owner.id and sub.product_id==product.id and sub.status=='PAUSED'
        and not (settings and settings.paused),'Exact active owner and PAUSED ASA subscription required.')
    require(stream.external_id==args.asin and stream.tracking_context=='GENERAL'
        and stream.baseline_version==BASELINE,'Exact ASA general Amazon.in identity required.')
    return sub


def preflight(app,args):
    require(all((args.owner,args.subscription,args.stream)),'Supply the owned subscription and stream UUIDs.')
    with readonly(app) as s:
        from backend.app.database import migrations as m
        heads=m.migration_context(s.connection()).get_current_heads()
        offline_current=(app.name=='test' and app.database=='stocktracker_v2_test' and heads in {('20261028_0024',),('20261029_0025',),('20261101_0026',),('20261223_0027',),('20261224_0028',),('20261224_0029',),('20261224_0030',),('20261224_0031',),('20261224_0032',),('20261224_0033',),('20261224_0034',),('20261225_0035',),('20261225_0036',)})
        require(offline_current or heads==('20261027_0022',),
            'Successor-aware helper requires reviewed migration 20261027_0022; obtain separate upgrade authorization. No state changed.')
        sub=owned(s,args)
        jobs=s.scalar(select(func.count()).select_from(RealCheckJob).join(db.ObservationStream,
            RealCheckJob.stream_id==db.ObservationStream.id).where(db.ObservationStream.provider_id==PROVIDER))
        empty=not jobs and s.scalar(select(func.count()).select_from(ProviderQuotaWindow).where(
            ProviderQuotaWindow.provider_id==PROVIDER))==0 and s.scalar(select(func.count()).select_from(
            ProviderQuotaReservation).where(ProviderQuotaReservation.provider_id==PROVIDER))==0
        control=s.get(ProviderExecutionControl,PROVIDER)
        empty=empty and control is None
        retained=getattr(args,'retain_uncertain_job',None)
        require(not (retained and getattr(args,'recover_predecessor',None)), 'Choose one exact review policy; no mixed recovery.')
        if retained is not None:
            debit=s.scalar(select(ProviderQuotaReservation).join(RealCheckJob,
                ProviderQuotaReservation.request_id==RealCheckJob.request_id)
                .where(RealCheckJob.id==retained,ProviderQuotaReservation.provider_id==PROVIDER))
            now=s.scalar(select(func.clock_timestamp()))
            proof=retained_asa_debit(s,retained,debit.id,now) if debit else None
            auth=s.get(Authorization,retained);job=s.get(RealCheckJob,retained)
            settings=s.get(db.UserSettings,args.owner)
            require(retained==RETAINED_UNCERTAIN_JOB and proof is not None and auth is not None
                and job.stream_id==args.stream and auth.owner_id==args.owner and auth.subscription_id==args.subscription
                and auth.subscription_updated_at==sub.updated_at
                and auth.settings_updated_at==(settings.updated_at if settings else None)
                and control is not None and not control.enabled and control.window_id==auth.window_id,
                'Exact retained RECONCILE/UNCERTAIN history and enabled emergency stop required; no settlement or reset.')
            print('Read-only review: old UNCERTAIN five credits remain held. ONE new five-credit authorization only.')
            print('Retained job:',retained,'debit:',debit.id,'reviewed stopped revision:',control.revision)
            return retained,control.revision
        predecessor=getattr(args,'recover_predecessor',None);stopped_revision=None
        if not empty:
            now=s.scalar(select(func.clock_timestamp()))
            previous=expired_asa_predecessor(s,predecessor,now)
            settings=s.get(db.UserSettings,args.owner)
            require(predecessor==REVIEWED_PREDECESSOR and previous is not None
                and previous.owner_id==args.owner and previous.subscription_id==args.subscription
                and previous.subscription_updated_at==sub.updated_at
                and previous.settings_updated_at==(settings.updated_at if settings else None)
                and s.get(RealCheckJob,predecessor).stream_id==args.stream
                and control is not None and not control.enabled and control.window_id==previous.window_id,
                'Prior ASA evidence requires exact expired, consented, owner-canceled, never-claimed review. No reset.')
            stopped_revision=control.revision
            print('Retained canceled predecessor:',predecessor,'reviewed stopped revision:',stopped_revision)
        else:require(predecessor is None,'Recovery requires the exact retained predecessor, not a fresh account.')
        print('Read-only ASA preflight passed:',args.asin,'/ in / GENERAL (delivery unverified) / PAUSED / ONE attempt / five credits.')
        return predecessor,stopped_revision


def inspect(app,args):
    require(args.job is not None,'Supply the exact printed job UUID.')
    with readonly(app) as s:
        job=s.get(RealCheckJob,args.job);auth=s.get(Authorization,args.job)
        require(job is not None and auth is not None,'Exact retained job/authorization not found.')
        stream,product=ASAChecks._stream(s,job.stream_id)
        debit=s.scalar(select(ProviderQuotaReservation).where(
            ProviderQuotaReservation.provider_id==PROVIDER,ProviderQuotaReservation.request_id==job.request_id))
        rows=s.scalars(select(db.StockCheckAttempt).where(db.StockCheckAttempt.real_job_id==job.id)).all()
        control=s.get(ProviderExecutionControl,PROVIDER)
        print('Job:',job.id,'request:',job.request_id,'state:',job.state,'generation:',job.generation)
        print('Owner:',auth.owner_id,'subscription:',auth.subscription_id,'stream:',stream.id)
        print('ASIN:',product.external_id,'country: in; delivery: UNVERIFIED; consented:',auth.consented_at is not None)
        print('Expiry UTC:',auth.expires_at.isoformat(),'latest 90-second claim start:',(auth.expires_at-timedelta(seconds=90)).isoformat())
        window=s.get(ProviderQuotaWindow,auth.window_id)
        print('Evidence mode:',window.evidence_mode,'recorded credit snapshot:',window.verified_remaining,
            '(not a current guaranteed balance; local expiry is not provider renewal)')
        print('Dispatch intent:',job.dispatch_intent_at is not None,'debit:',debit.state if debit else 'NONE',
            'credits:',debit.units if debit else 0,'saved observations:',len(rows))
        for row in rows:
            print('Observation:',row.id,'availability:',row.availability,'INR price:',row.price_amount,
                'receipt UTC:',row.observed_at,'verified PIN:',row.verified_pin)
            if row.error_code:
                print('Response rejection:',safe_asa_response_detail(PROVIDER,row.error_details) or 'NOT_RETAINED')
        print('Emergency stop:',control is not None and not control.enabled)
        now=s.scalar(select(func.clock_timestamp()))
        print('Expired never-claimed recovery proof: pending owner cancellation:',
            expired_asa_predecessor(s,job.id,now,pending=True) is not None,
            'closed predecessor:',expired_asa_predecessor(s,job.id,now) is not None)
        print('Stopped control revision:',control.revision if control else None)
        print('No exact account balance or live response headers are inferred by this diagnostic.')


def claim_time(app,job_id):
    with readonly(app) as s:
        auth=s.get(Authorization,job_id);job=s.get(RealCheckJob,job_id)
        require(auth is not None and job is not None and job.state=='READY' and job.generation==0,
            'No untouched ASA authorization; stop without retry.')
        now=s.scalar(select(func.clock_timestamp()));cutoff=auth.expires_at-timedelta(seconds=90)
        print('Latest safe claim-start UTC:',cutoff.isoformat(),'remaining seconds:',max(0,int((cutoff-now).total_seconds())))
        print('Expiry IST:',auth.expires_at.astimezone(IST).isoformat(),
            'latest safe claim-start IST:',cutoff.astimezone(IST).isoformat())
        require(now<cutoff,'Authorization has insufficient lease time; stop. Do not provision a replacement.')
        require(auth.consented_at is not None,'Authenticated owner consent has not been recorded.')


def prepare(app,migration,args):
    recovery=preflight(app,args)
    predecessor,stopped_revision=recovery
    retained=getattr(args,'retain_uncertain_job',None)
    retained_debit=None
    if retained is not None:
        confirm('Keep the old RECONCILE job, UNKNOWN observation and UNCERTAIN debit unchanged. No refund or billing settlement.',
            'RETAIN ASA UNCERTAIN '+str(retained))
        confirm('Explicit reauthorization of this reviewed emergency-stop revision only. A fresh Free snapshot must fund five new credits plus a separate five-credit hold.',
            'REAUTHORIZE ASA '+str(stopped_revision))
        with readonly(app) as s:
            retained_debit=s.scalar(select(ProviderQuotaReservation.id).join(RealCheckJob,
                ProviderQuotaReservation.request_id==RealCheckJob.request_id).where(RealCheckJob.id==retained,
                ProviderQuotaReservation.provider_id==PROVIDER))
    elif predecessor is not None:
        confirm('Retain the exact canceled predecessor and its original consent/window. ONE new attempt only; no later recovery chain.',
            'REVIEW ASA PREDECESSOR '+str(predecessor))
        confirm('SEPARATE REAUTHORIZATION of the reviewed stopped revision only, with fresh Free/source evidence. No stop is cleared yet.',
            'REAUTHORIZE ASA '+str(stopped_revision))
    confirm('''Separate human review: active Free workspace, verified FREE credits, exhaustion rejects requests,
no other workspace consumption and approved source use. Stop if any fact is unknown.''', 'FREE ASA SOURCE REVIEWED')
    confirm('''Verify every paid route is blocked: paid balance, payment method, top-up, auto-top-up,
invoice/workspace billing or alternative spending. No billing customer/transactions and no auto-top-up shown
are not sufficient by themselves. UNKNOWN means STOP before key entry or provisioning.''', 'PAID ROUTES BLOCKED')
    # All account inputs, owner login readiness and hidden input precede the short
    # authorization interval. No old response/marketing grant fills these values.
    confirm('Owner: sign in at the trusted private HTTPS website and prepare Console B before continuing. No operator SQL consent.', 'OWNER READY')
    credential=None;provisioned=False
    try:
        require(sys.stdin.isatty() and sys.stdout.isatty(),'Use a private interactive terminal without transcription.')
        with warnings.catch_warnings():
            warnings.simplefilter('error',getpass.GetPassWarning)
            credential=ASAOperatorCredential(getpass.getpass('ASA key (hidden backend memory only; never saved): '))
        credential.resolve(PROVIDER)
        print('Refresh the verified FREE-credit balance now. No provider renewal timestamps are requested.')
        grant=int(input('Observed FREE workspace grant (integer credits): '))
        remaining=int(input('Fresh observed available FREE credits (integer, not requests): '))
        with readonly(app) as s:reviewed_at=s.scalar(select(func.clock_timestamp()))
        expiry=reviewed_at+timedelta(minutes=5)
        policy_type=ASARetainedDebitSnapshot if retained is not None else ASAFreeCreditSnapshot
        extra=dict(retained_job_id=retained,retained_debit_id=retained_debit,stopped_revision=stopped_revision) if retained else {}
        policy=policy_type(verified_at=reviewed_at,expires_at=expiry,free_grant=grant,
            available_credits=remaining,evidence_id=uuid4(),free_plan_verified=True,
            free_credits_verified=True,paid_spend_blocked=True,exhaustion_rejects_verified=True,
            source_use_verified=True,exclusive_account_verified=True,**extra)
        confirm('SEPARATE AUTHORIZATION: provision ONE five-credit Free window, operator approval and owned job. No HTTP or consent yet.', 'PROVISION ASA ONE')
        require(preflight(app,args)==recovery,'Reviewed predecessor/stop revision changed. No window provisioned; stop for review.')
        with readonly(app) as s:now=s.scalar(select(func.clock_timestamp()))
        require(now-reviewed_at<=timedelta(seconds=60),'Credit snapshot review is stale; no window provisioned. Stop for fresh review.')
        require(now+timedelta(seconds=120)<expiry,'Local snapshot authorization has insufficient remaining time.')
        window=provision_window(migration,policy);provisioned=True
        revision=approve_execution(migration,PROVIDER,ExecutionApproval(window,uuid4(),expiry,True,True),
            expected_stopped_revision=stopped_revision)
        request_id=uuid4()
        approval_type=ASARetainedDebitApproval if retained is not None else OneShotApproval
        bindings=dict(retained_job_id=retained) if retained else dict(canceled_predecessor_id=predecessor)
        job=authorize_asa(migration,approval_type(args.owner,args.subscription,args.stream,
            request_id,window,revision,uuid4(),expiry,**bindings))
        print('Window:',window,'approval revision:',revision,'request:',request_id,'job:',job)
        print('Snapshot mode: ASA_FREE_SNAPSHOT; local expiry UTC:',expiry.isoformat(),'(NOT provider renewal).')
        print('Latest claim-start UTC:',(expiry-timedelta(seconds=90)).isoformat())
        print('Local expiry IST:',expiry.astimezone(IST).isoformat(),
            'latest claim-start IST:',(expiry-timedelta(seconds=90)).astimezone(IST).isoformat())
        input('Owner: grant authenticated HTTPS consent in Console B, then press Enter here: ')
        claim_time(app,job)
        confirm('FINAL SEPARATE EXECUTION APPROVAL: ONE genuine ASA GET; five credits; no retry, fallback, path probe or monitoring.', 'SEND ASA ONE '+str(request_id))
        claim_time(app,job)
        with ASAExecutor(app,credential) as executor:
            claim=executor.jobs.claim_one_shot(job,lease_seconds=90)
            require(claim is not None,'No exact valid ASA claim; stop without rerunning.')
            result=asyncio.run(executor.run(claim))
            print('Executor result:',result.status,'observation:',result.observation_id)
        print('Attempt finished or ambiguous. Do not retry or provision another window. Inspect retained evidence.')
    finally:
        if credential is not None:credential.clear()
        if provisioned:
            stop_execution(migration,PROVIDER)
            print('ASA account-wide emergency stop recorded; no refund or reset. Clair controls unchanged.')


def main():
    parser=SafeParser(description=__doc__)
    parser.add_argument('operation',choices=('preflight','prepare','inspect'))
    for name in ('owner','subscription','stream','job'):parser.add_argument('--'+name,type=UUID)
    parser.add_argument('--recover-predecessor',type=UUID)
    parser.add_argument('--retain-uncertain-job',type=UUID)
    parser.add_argument('--asin',default='B0GQTSHLLR')
    try:
        args=parser.parse_args()
        from backend.app.products.normalization import normalize_amazon_in_product
        require(normalize_amazon_in_product(args.asin).identity.product_id==args.asin,'Canonical uppercase ASIN required.')
        app,migration=targets()
        if args.operation=='inspect':inspect(app,args)
        elif args.operation=='preflight':preflight(app,args)
        else:prepare(app,migration,args)
        return 0
    except Stop as error:
        print('STOP: '+str(error),file=sys.stderr)
        return 1
    except (Exception,KeyboardInterrupt):
        print('STOP: ASA operation blocked or interrupted; private details withheld. Do not retry or reset.',file=sys.stderr)
        return 1


if __name__=='__main__':raise SystemExit(main())
