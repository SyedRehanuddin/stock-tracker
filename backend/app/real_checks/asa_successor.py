"""SELECT-only retained-debit proof. No settlement, cancellation or provider call."""
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

from sqlalchemy import select

from ..database.models import ObservationStream, StockCheckAttempt
from ..quotas.models import ProviderQuotaWindow as Window, ProviderQuotaReservation as Debit
from .models import RealCheckJob as Job, RealCheckBeneficiary as Beneficiary
from .one_shot import OneShotApproval
from .one_shot_models import ClairOneShotAuthorization as Authorization

PROVIDER='amazon-scraper-api'


@dataclass(frozen=True,kw_only=True)
class ASARetainedDebitApproval(OneShotApproval):
    retained_job_id: UUID

    def __post_init__(self):
        super().__post_init__()
        if (not isinstance(self.retained_job_id,UUID) or self.canceled_predecessor_id is not None
                or self.consented_abandonment is not None):
            raise ValueError('Separate exact retained-debit review required')


def retained_asa_debit(session,job_id,debit_id,now,*,new_window_id=None):
    """Exactly canceled cycle 1 + terminal uncertain cycle 2, and at most cycle 3.

    The earlier debit remains UNCERTAIN and fully consumed. This function never
    asserts that dashboard evidence settled it, or that a fresh balance is exact
    billing reconciliation. No arbitrary/repeated recovery chains are accepted.
    """
    if not isinstance(job_id,UUID) or not isinstance(debit_id,UUID):return None
    jobs=session.scalars(select(Job).join(ObservationStream,Job.stream_id==ObservationStream.id)
        .where(ObservationStream.provider_id==PROVIDER).order_by(Job.cycle_number,Job.id).limit(4)).all()
    if len(jobs) not in {2,3} or [j.cycle_number for j in jobs]!=list(range(1,len(jobs)+1)):return None
    first,old=jobs[:2]
    if (old.id!=job_id or first.stream_id!=old.stream_id or first.source_origin!=old.source_origin
            or first.kind!=old.kind or old.kind!='PROVIDER_EXECUTION'
            or old.source_origin not in {'NATIVE_HTTPS','OFFLINE_FIXTURE'}
            or first.state!='CANCELED' or first.generation!=0
            or any(getattr(first,k) is not None for k in ('claim_digest','claimed_at','lease_expires_at',
                'dispatch_intent_at','sponsor_id','subscription_id','subscription_updated_at','settings_updated_at'))
            or old.state!='RECONCILE' or old.generation!=1 or old.dispatch_intent_at is None
            or any(getattr(old,k) is not None for k in ('claim_digest','claimed_at','lease_expires_at','asa_successor_of'))
            or first.finished_at is None or old.finished_at is None
            or now<old.finished_at+timedelta(seconds=90)):return None
    a,b=session.get(Authorization,first.id),session.get(Authorization,old.id)
    if (a is None or b is None or a.consented_at is None or b.consented_at is None
            or a.owner_id!=b.owner_id or a.subscription_id!=b.subscription_id
            or a.window_id==b.window_id or not a.expires_at<=first.finished_at<=b.approved_at
            or b.expires_at>now or old.sponsor_id!=b.owner_id or old.subscription_id!=b.subscription_id
            or old.subscription_updated_at!=b.subscription_updated_at or old.settings_updated_at!=b.settings_updated_at):return None
    stream=session.get(ObservationStream,old.stream_id)
    if (stream is None or stream.tracking_context!='GENERAL' or stream.baseline_version!='asa-general-provider-receipt-v1'
            or stream.simulated):return None
    windows=session.scalars(select(Window).where(Window.provider_id==PROVIDER).limit(4)).all()
    expected={a.window_id,b.window_id}
    if new_window_id is not None:expected.add(new_window_id)
    if {w.id for w in windows}!=expected:return None
    for auth in (a,b):
        w=next(w for w in windows if w.id==auth.window_id)
        if (w.evidence_mode!='ASA_FREE_SNAPSHOT' or w.billing_unit!='LEGACY_UNITS' or w.cap!=5 or w.unit_cost!=5
                or w.asa_retained_job_id is not None
                or not (w.entitlement_verified and w.boundary_verified and w.paid_spend_blocked)
                or w.starts_at!=w.verified_at or w.ends_at!=w.verified_until or w.ends_at>now
                or w.ends_at>w.starts_at+timedelta(minutes=5)
                or not w.starts_at<=auth.approved_at<=auth.consented_at<auth.expires_at<=w.ends_at):return None
    old_window=next(w for w in windows if w.id==b.window_id)
    if old_window.starts_at<first.finished_at:return None
    if len(jobs)==3:
        successor=jobs[2];c=session.get(Authorization,successor.id)
        if (new_window_id is None or c is None or c.window_id!=new_window_id
                or successor.asa_successor_of!=old.id or successor.stream_id!=old.stream_id
                or successor.source_origin!=old.source_origin or c.owner_id!=b.owner_id
                or c.subscription_id!=b.subscription_id):return None
    else:successor=None
    rows=session.scalars(select(Debit).where(Debit.provider_id==PROVIDER).limit(3)).all()
    debit=next((r for r in rows if r.id==debit_id),None)
    if (debit is None or debit.request_id!=old.request_id or debit.window_id!=b.window_id
            or debit.state!='UNCERTAIN' or debit.units!=5 or debit.billing_unit!='LEGACY_UNITS'
            or debit.dispatched_at is None or debit.settled_at is None
            or not old.dispatch_intent_at<=debit.dispatched_at<=debit.settled_at<=old.finished_at):return None
    if any(r.id!=debit.id and (successor is None or r.window_id!=new_window_id
            or r.request_id!=successor.request_id) for r in rows) or len(rows)>2:return None
    beneficiaries=session.scalars(select(Beneficiary).where(Beneficiary.job_id.in_([first.id,old.id]))).all()
    if (len(beneficiaries)!=1 or beneficiaries[0].job_id!=old.id or beneficiaries[0].generation!=1
            or beneficiaries[0].user_id!=b.owner_id or beneficiaries[0].subscription_id!=b.subscription_id
            or beneficiaries[0].subscription_updated_at!=b.subscription_updated_at
            or beneficiaries[0].settings_updated_at!=b.settings_updated_at):return None
    observations=session.scalars(select(StockCheckAttempt).where(StockCheckAttempt.provider_id==PROVIDER).limit(3)).all()
    saved=[r for r in observations if r.real_job_id==old.id]
    if (len(saved)!=1 or saved[0].stream_id!=old.stream_id or saved[0].availability!='UNKNOWN'
            or saved[0].error_code!='INVALID_DATA' or saved[0].price_amount is not None
            or saved[0].price_currency is not None or saved[0].observed_at is not None
            or saved[0].simulated
            or any(r.real_job_id!=old.id and (successor is None or r.real_job_id!=successor.id
                or r.stream_id!=old.stream_id) for r in observations)):
        return None
    return debit


def window_hold(session,window,now):
    """Allow only this window's immutable five-credit retained hold, never others."""
    if window.asa_retained_job_id is None:return None
    debit=retained_asa_debit(session,window.asa_retained_job_id,window.asa_retained_debit_id,
        now,new_window_id=window.id)
    if (debit is None or window.provider_id!=PROVIDER or window.evidence_mode!='ASA_FREE_SNAPSHOT'
            or window.cap!=5 or window.unit_cost!=5 or window.verified_remaining<10):return None
    old=session.get(Job,window.asa_retained_job_id)
    auth=session.get(Authorization,old.id)
    if (window.starts_at<max(old.finished_at+timedelta(seconds=90),auth.expires_at)
            or window.evidence_id in {auth.evidence_id,session.get(Window,auth.window_id).evidence_id}):return None
    return debit.id
