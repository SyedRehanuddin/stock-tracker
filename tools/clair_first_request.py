"""Explicit first-request operator composition. Never invoked by app/workers.

preflight/inspect are read-only. prepare requires two separate confirmations;
it can send ONE real request. Do not execute during procedure preparation.
"""
import argparse
import asyncio
from contextlib import contextmanager
from datetime import timedelta, timezone
import getpass
import os
from pathlib import Path
import sys
from uuid import UUID, uuid4
import warnings

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session
from backend.app.database import migrations as m, models as db
from backend.app.database.config import DatabaseSettings
from backend.app.database.safety import Target, assert_permissions
from backend.app.database.session import build_engine
from backend.app.operations.configuration import routing_overrides_present
from backend.app.quotas.controls import ExecutionApproval, ProviderExecutionControl, approve_execution, stop_execution
from backend.app.quotas.models import ProviderQuotaWindow, ProviderQuotaReservation
from backend.app.quotas.service import provision_window
from backend.app.quotas.usd import ClairFreeSingleRequest, FREE_SINGLE_ESTIMATE
from backend.app.real_checks.models import RealCheckJob
from backend.app.real_checks.one_shot import (OneShotApproval, authorize_one_shot, expired_unsent_authorization,
    ConsentedAbandonmentReview, consented_abandonment_chain)
from backend.app.real_checks.one_shot_models import ClairOneShotAuthorization
from backend.app.real_checks.provider_execution import ClairProviderExecutor, ProviderChecks

ROOT = Path(__file__).resolve().parents[1]
ASIN, PIN = 'B0GQTSHLLR', '700001'
KEY_NAME = 'STOCKTRACKER_CLAIR_API_KEY'
REVIEWED_CONSENTED_CHAIN = ConsentedAbandonmentReview(
    UUID('64207609-87df-462b-891b-61e47c004cdf'), UUID('b044d6c0-3d2c-4cdd-b4c4-6c0e0a13c218'))


class Stop(RuntimeError):
    """Only fixed operator-safe text belongs here."""


class SafeParser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, 'STOP: invalid command/UUID arguments; values withheld. Never pass a key as an argument.\n')


def require(condition, message):
    if not condition:
        raise Stop(message)


def confirm(message, phrase):
    require(sys.stdin.isatty() and sys.stdout.isatty(), 'Use an interactive private terminal, not a pipe/transcript.')
    require(input(message + '\nType ' + phrase + ': ') == phrase, 'Confirmation declined; do not continue.')


def targets():
    settings = DatabaseSettings.from_environment(env_file=ROOT / '.env')
    require(settings.url.host in {'localhost', '127.0.0.1', '::1'}
        and settings.url.database == 'stocktracker_v2' and settings.url.username == 'stocktracker_app',
        'Dedicated loopback development application target required.')
    return (Target(settings, 'stocktracker_v2', 'stocktracker_app', 'dev', 'application'),
            m.load_target('dev', 'migration', env_file=ROOT / '.env'))


@contextmanager
def readonly(target):
    require(not routing_overrides_present(), 'Connection routing overrides require review before any operation.')
    engine = build_engine(target.settings)
    try:
        with Session(engine) as session, session.begin():
            session.execute(text('SET TRANSACTION READ ONLY'))
            session.execute(text("SET LOCAL statement_timeout='10s'"))
            assert_permissions(session.connection(), target)
            heads=m.migration_context(session.connection()).get_current_heads()
            offline_current=(target.name=='test' and target.database=='stocktracker_v2_test' and heads in {('20261028_0024',),('20261029_0025',),('20261101_0026',),('20261223_0027',),('20261224_0028',),('20261224_0029',),('20261224_0030',),('20261224_0031',),('20261224_0032',),('20261224_0033',),('20261224_0034',),('20261225_0035',),('20261225_0036',)})
            require(offline_current or heads in {('20261025_0020',),('20261025_0021',),('20261027_0022',)},
                    'Expected reviewed revision 20261025_0020, 20261025_0021 or 20261027_0022; stop for schema review.')
            yield session
    finally:
        engine.dispose()


def owned_tuple(session, owner, subscription, stream_id):
    user, sub = session.get(db.User, owner), session.get(db.UserSubscription, subscription)
    stream, product = ProviderChecks._stream(session, stream_id)
    settings = session.scalar(select(db.UserSettings).where(db.UserSettings.user_id == owner))
    require(user is not None and user.status == 'ACTIVE' and sub is not None
        and sub.user_id == owner and sub.status == 'PAUSED' and sub.product_id == product.id
        and not (settings and settings.paused), 'Exact active owner and unchanged PAUSED subscription required.')
    require(stream.provider_id == 'clair' and stream.namespace == 'amazon-in'
        and stream.external_id == ASIN and stream.tracking_context == 'PIN:' + PIN
        and not stream.simulated, 'Only the fixed Clair Amazon.in ASIN/PIN context is allowed.')
    return sub


def preflight(app, args):
    require(all((args.owner, args.subscription, args.stream)), 'Supply owner, subscription and stream UUIDs from authenticated owner discovery.')
    with readonly(app) as s:
        m.verify_schema(s.connection(),revision=m.migration_context(s.connection()).get_current_heads()[0])
        sub = owned_tuple(s, args.owner, args.subscription, args.stream)
        require(s.scalar(select(func.count()).select_from(ProviderQuotaReservation).where(
            ProviderQuotaReservation.provider_id=='clair'))==0, 'Prior Clair billing exists; separate reconciliation required.')
        require(s.scalar(select(func.count()).select_from(db.StockCheckAttempt).where(
            db.StockCheckAttempt.provider_id=='clair'))==0, 'Prior Clair observations exist; this first-request helper cannot continue.')
        windows=s.scalars(select(ProviderQuotaWindow).where(ProviderQuotaWindow.provider_id=='clair').limit(3)).all()
        jobs=s.scalars(select(RealCheckJob).join(db.ObservationStream,RealCheckJob.stream_id==db.ObservationStream.id)
            .where(db.ObservationStream.provider_id=='clair').limit(3)).all()
        control=s.get(ProviderExecutionControl,'clair')
        predecessor=stopped_revision=None
        if windows or jobs or control is not None:
            require(control is not None and not control.enabled,
                'Prior state needs review; no general reset or stop override is allowed.')
            now=s.scalar(select(func.clock_timestamp()))
            if len(windows)==len(jobs)==1:
                previous=expired_unsent_authorization(s,jobs[0],now)
                require(previous is not None and previous.window_id==windows[0].id
                    and control.window_id==windows[0].id and previous.owner_id==args.owner
                    and previous.subscription_id==args.subscription and jobs[0].stream_id==args.stream,
                    'Old attempt must first be closed by authenticated owner cancellation and prove expired/unconsented/never dispatched.')
                predecessor=jobs[0].id
            elif len(windows)==len(jobs)==2:
                previous=consented_abandonment_chain(s,REVIEWED_CONSENTED_CHAIN,now)
                require(previous is not None and control.window_id==previous[1].window_id
                    and all(a.owner_id==args.owner and a.subscription_id==args.subscription for a in previous)
                    and all(j.stream_id==args.stream for j in jobs),
                    'Exact reviewed consented chain must first be owner-canceled, expired and proven never claimed or billed.')
                predecessor=REVIEWED_CONSENTED_CHAIN
            else:
                raise Stop('Prior state needs review; no arbitrary or repeated recovery chain is allowed.')
            stopped_revision=control.revision
            print('Retained canceled predecessor:',predecessor,'reviewed stopped revision:',stopped_revision)
        print('Read-only preflight OK: owner', args.owner, 'subscription', sub.id, 'stream', args.stream)
        print('Clair /', ASIN, '/ in /', PIN, '/ PAUSED / max USD 0.0115 / ONE attempt')
        print('Existing next-check UTC:', sub.next_check_at.isoformat())
        return sub.next_check_at,predecessor,stopped_revision


def inspect(app, job_id):
    require(job_id is not None, 'Supply the printed job UUID with --job.')
    with readonly(app) as s:
        job, auth = s.get(RealCheckJob, job_id), s.get(ClairOneShotAuthorization, job_id)
        require(job is not None and auth is not None, 'Exact retained one-shot job not found; inspect partial IDs without creating another.')
        stream, product = ProviderChecks._stream(s, job.stream_id)
        require(stream.provider_id == 'clair' and stream.external_id == ASIN
            and stream.tracking_context == 'PIN:' + PIN, 'Wrong immutable request context.')
        # Read retained billing even if owner eligibility changed after dispatch.
        # No mutation or new authorization is permitted by this diagnostic path.
        sub = s.get(db.UserSubscription, auth.subscription_id)
        require(sub is None or (sub.user_id == auth.owner_id and sub.product_id == product.id), 'Retained owner binding mismatch.')
        window = s.get(ProviderQuotaWindow, auth.window_id)
        require(window is not None and window.evidence_mode == FREE_SINGLE_ESTIMATE
            and window.unit_cost == window.cap == 11500 and window.billing_unit == 'USD_MICROS'
            and job.source_origin == 'NATIVE_HTTPS', 'Wrong mode, budget or provenance; stop.')
        debits = s.scalars(select(ProviderQuotaReservation).where(
            ProviderQuotaReservation.provider_id == 'clair', ProviderQuotaReservation.request_id == job.request_id)).all()
        rows = s.scalars(select(db.StockCheckAttempt).where(db.StockCheckAttempt.real_job_id == job.id)).all()
        require(len(debits) <= 1 and len(rows) <= 1, 'Unexpected duplicate debit/observation; stop.')
        print('Job:', job.id, 'request:', job.request_id, 'state:', job.state, 'generation:', job.generation)
        print('Owner:', auth.owner_id, 'subscription:', auth.subscription_id, 'stream:', job.stream_id)
        print('Window:', window.id, 'approval revision:', auth.approval_revision, 'consented:', auth.consented_at is not None)
        print('Local expiry UTC:', window.verified_until.isoformat(), '(NOT provider reset)')
        print('Recorded estimated display, micro-USD:', window.verified_remaining, '(NOT exact balance); max authorized USD: 0.0115')
        print('Subscription state:', sub.status if sub else 'REMOVED', 'snapshot unchanged:', bool(sub and sub.updated_at == auth.subscription_updated_at))
        print('Current next-check UTC:', sub.next_check_at if sub else None)
        now=s.scalar(select(func.clock_timestamp()))
        print('Expired unsent proof while READY:',expired_unsent_authorization(s,job,now,state='READY') is not None,
              'closed-predecessor proof:',expired_unsent_authorization(s,job,now) is not None)
        control=s.get(ProviderExecutionControl,'clair')
        print('Local emergency stop:',control is not None and not control.enabled,
              'current control revision:',control.revision if control else None)
        if job.id==REVIEWED_CONSENTED_CHAIN.consented_job_id:
            print('Reviewed consented chain pending owner cancellation:',
                consented_abandonment_chain(s,REVIEWED_CONSENTED_CHAIN,now,pending=True) is not None,
                'closed chain:',consented_abandonment_chain(s,REVIEWED_CONSENTED_CHAIN,now) is not None)
        for d in debits:
            require(d.window_id == auth.window_id and d.units == 11500 and d.billing_unit == 'USD_MICROS', 'Debit binding mismatch.')
            print('Debit:', d.id, d.state, 'micro-USD:', d.units, 'dispatch recorded:', d.dispatched_at is not None)
        for r in rows:
            require(r.stream_id == job.stream_id and r.provider_id == 'clair' and not r.simulated
                and r.tracking_context == 'PIN:' + PIN and r.verified_pin in {None, PIN}, 'Observation context mismatch.')
            require((r.price_amount is None and r.price_currency is None) or r.price_currency == 'INR', 'Unexpected price currency; stop for review.')
            print('Observation:', r.id, 'availability:', r.availability, 'price:', str(r.price_amount) if r.price_amount is not None else None, 'currency:', r.price_currency)
            print('Returned PIN:', r.verified_pin, 'error:', r.error_code)
            print('Started / received / completed UTC:', r.check_started_at, r.observed_at, r.check_completed_at)
        print('No raw HTTP status or exact balance header is retained by ExecutionOutcome. Do not infer balance from the estimate.')


def show_claim_deadline(app,job_id):
    """SELECT-only timing feedback; never a claim or an extension of permission."""
    with readonly(app) as s:
        auth,job=s.get(ClairOneShotAuthorization,job_id),s.get(RealCheckJob,job_id)
        now=s.scalar(select(func.clock_timestamp()))
        require(auth is not None and auth.consented_at is not None and job is not None and job.state=='READY',
            'Consent absent or job changed; STOP without retry.')
        cutoff=auth.expires_at-timedelta(seconds=90)
        print('Database UTC:',now.isoformat(),'local authorization expiry UTC:',auth.expires_at.isoformat(),flush=True)
        print('Latest claim-start UTC:',cutoff.isoformat(),'IST:',
            cutoff.astimezone(timezone(timedelta(hours=5,minutes=30))).isoformat(),flush=True)
        print('Remaining until claim cutoff (seconds):',f'{(cutoff-now).total_seconds():.3f}',
            '(not a claim; time/locks can still fence execution)',flush=True)
        require(now<=cutoff,'Claim-start deadline passed; no claim or request performed. STOP; do not renew or retry.')
        return auth.expires_at,now


def prepare(app, migration, args):
    due_before,predecessor,stopped_revision = preflight(app, args)
    require(args.evidence is not None, 'Supply a UUID referencing your truthful private evidence record, not invented evidence.')
    consented_review=predecessor if type(predecessor) is ConsentedAbandonmentReview else None
    if predecessor is not None:
        with readonly(app) as s:
            identifiers=(consented_review.first_job_id,consented_review.consented_job_id) if consented_review else (predecessor,)
            previous=[s.get(ClairOneShotAuthorization,key) for key in identifiers]
            old_evidence={a.evidence_id for a in previous}|{s.get(ProviderQuotaWindow,a.window_id).evidence_id for a in previous}
            require(args.evidence not in old_evidence,
                    'A fresh review evidence reference is required; never reuse the old approval evidence.')
    require(KEY_NAME not in os.environ, 'Inherited provider key detected; review/remove it before hidden rotated-key input.')
    confirm('Truthfully reviewed: active Free, no card/paid route, exhaustion rejects, current cost <= USD 0.0115, display approximately USD 0.99?', 'FREE-ONLY')
    confirm('Truthfully reviewed: account eligibility/private source-use and retention basis; exclusive use across ALL Clair APIs/keys during this attempt? No public images or notifications approved.', 'REVIEWED')
    if predecessor is not None:
        if consented_review:
            confirm('SEPARATE REVIEW: abandon only the exact two never-claimed predecessors, retaining the original owner consent and all evidence. New consent will be required.',
                'ABANDON CONSENTED ONCE')
        confirm('SEPARATE REAUTHORIZATION: retain canceled predecessor '+str(predecessor)+
            ' and intentionally replace stopped revision '+str(stopped_revision)+
            ' with a NEW finite one-request approval after fresh review. This does not resume monitoring.', 'REAUTHORIZE CLAIR')
    confirm('SEPARATE AUTHORIZATION: create ONE estimated Free window, finite operator control and exact owned one-shot job. This does NOT send HTTP or grant owner consent.', 'PROVISION ONE')
    started = False
    try:
        # Account evidence was just reviewed. DB clock is local timing evidence,
        # not a claim about the provider billing reset or exact account balance.
        with readonly(app) as s:
            now = s.scalar(select(func.clock_timestamp()))
        expiry = now + timedelta(minutes=5)
        policy = ClairFreeSingleRequest(verified_at=now, expires_at=expiry,
            estimated_remaining_usd='0.99', request_cost_usd='0.0115', evidence_id=args.evidence,
            free_plan_verified=True, no_card_verified=True, exhaustion_stops_verified=True)
        request_id = uuid4()
        print('Unique attempt request UUID:', request_id)
        started = True  # Any commit ambiguity from here ends this preparation.
        window_id = provision_window(migration, policy)
        print('Window UUID:', window_id, flush=True)
        revision = approve_execution(migration, 'clair', ExecutionApproval(window_id, args.evidence, expiry, True, True),
            expected_stopped_revision=stopped_revision)
        print('Control revision:', revision, flush=True)
        job_id = authorize_one_shot(migration, OneShotApproval(args.owner, args.subscription, args.stream,
            request_id, window_id, revision, args.evidence, expiry,
            canceled_predecessor_id=None if consented_review else predecessor,consented_abandonment=consented_review))
        print('JOB UUID:', job_id, 'local expiry UTC:', expiry.isoformat(), flush=True)
        print('Owner: grant consent in your existing authenticated HTTPS session, then return here. Never edit consent using SQL.')
        input('Press Enter ONLY after the owner POST returned CONSENTED / PAUSED: ')
        expiry,now=show_claim_deadline(app,job_id)
        require(now+timedelta(seconds=120)<expiry,
            'Insufficient pre-key lifetime (more than 120 seconds required); STOP without retry.')
        key = None
        try:
            with warnings.catch_warnings():
                warnings.simplefilter('error', getpass.GetPassWarning)
                key = getpass.getpass('Rotated Clair key, hidden in this backend executor process only: ')
            require(1 <= len(key) <= 512 and all(33 <= ord(c) <= 126 for c in key), 'Invalid credential format; no request made.')
            os.environ[KEY_NAME] = key
            key = None
            show_claim_deadline(app,job_id)
            confirm('SEPARATE FINAL EXECUTION AUTHORIZATION: ONE real GET for ' + ASIN + ' / in / ' + PIN
                + ', maximum authorized USD 0.0115. No retry, fallback or second window.', 'SEND ONE ' + str(request_id))
            show_claim_deadline(app,job_id)
            with ClairProviderExecutor(app) as executor:
                claim = executor.jobs.claim_one_shot(job_id, lease_seconds=90)
                require(claim is not None and claim.request_id == request_id and claim.stream_id == args.stream,
                        'No exact valid claim; STOP. Do not rerun.')
                outcome = asyncio.run(executor.run(claim))  # The only live executor invocation.
                print('Outcome:', outcome.status, 'observation UUID:', outcome.observation_id)
                with readonly(app) as s:
                    sub = s.get(db.UserSubscription, args.subscription)
                    require(sub is not None and sub.status == 'PAUSED' and sub.next_check_at == due_before,
                            'Subscription state/due time changed; STOP for read-only review, never reset it.')
                    print('PAUSED and original next-check time preserved.')
        finally:
            key = None
            os.environ.pop(KEY_NAME, None)
    finally:
        if started:
            try:
                stop_execution(migration, 'clair')
                print('Clair account-wide local emergency stop recorded. No refund, retry or job reset.')
            except Exception:
                raise Stop('Durable stop could not be confirmed. Keep all executors/workers off; review privately.') from None


def main():
    parser = SafeParser(description=__doc__)
    parser.add_argument('action', choices=('preflight', 'prepare', 'inspect', 'stop'))
    for name in ('owner', 'subscription', 'stream', 'evidence', 'job'):
        parser.add_argument('--' + name, type=UUID)
    args = parser.parse_args()
    try:
        app, migration = targets()
        if args.action == 'preflight':
            preflight(app, args)
        elif args.action == 'prepare':
            prepare(app, migration, args)
        elif args.action == 'inspect':
            inspect(app, args.job)
        else:
            confirm('Database-only account-wide Clair emergency stop; does not unsend or refund.', 'STOP CLAIR')
            stop_execution(migration, 'clair')
            print('Clair stopped locally; no provider request.')
        return 0
    except Stop as error:
        print('STOP:', error, file=sys.stderr)
    except (Exception, KeyboardInterrupt):
        print('STOP: operation incomplete or ambiguous; details withheld. Inspect printed IDs. Never rerun prepare/send or expose raw errors.', file=sys.stderr)
    return 1


if __name__ == '__main__':
    raise SystemExit(main())
