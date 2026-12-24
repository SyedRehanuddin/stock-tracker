"""Private owner readiness projection. No admission, dispatch, settlement or recovery."""
from contextlib import contextmanager
from typing import Literal
from uuid import UUID
from pydantic import AwareDatetime
from sqlalchemy import select,func,text
from ..auth.service import AuthFailure
from ..database.models import Product,UserSettings,ObservationStream,StockCheckAttempt
from ..database.session import build_session_factory,session_scope
from ..notifications.coordination import coordinate
from ..settings.service import effective_settings
from ..settings.schemas import PublicInterval
from ..observations.price_history import PrivateNativeOrigin,history_scope,project_history
from ..quotas.controls import ProviderExecutionControl
from ..quotas.models import ProviderQuotaReservation
from ..quotas.service import QuotaDenied,_active,_balance,_provider_idle
from ..quotas.usd import USD_MICROS
from ..tracking_reads.schemas import Contract
from ..tracking_reads.projection import bounded_response
from ..watchlist.service import WatchlistService,not_found,tracking_response
from .models import RealCheckJob
from .one_shot_models import ClairOneShotAuthorization as Authorization

Reason=Literal['RECURRING_DISABLED','MONITORING_PAUSED','ACCOUNT_PAUSED','AUTHORIZATION_REQUIRED',
    'EMERGENCY_STOP','BUDGET_BLOCKED','BILLING_UNCERTAIN','PROVIDER_ERROR','ASA_LIVE_BLOCKED',
    'IN_FLIGHT','RATE_LIMITED','STALE_LEASE']


class Readiness(Contract):
    subscription_id: UUID
    provider: Literal['clair','amazon-scraper-api']
    asin: str
    pin: str | None
    observed_at: AwareDatetime
    subscription_status: Literal['PAUSED','ACTIVE']
    account_requests_allowed: bool
    settings_configured: bool
    interval_seconds: int
    interval_editable: bool
    saved_due_at: AwareDatetime
    last_attempt_at: AwareDatetime | None
    last_successful_at: AwareDatetime | None
    provider_error: bool
    budget_status: Literal['BLOCKED','VERIFIED_CAP_AVAILABLE']
    emergency_stop: bool
    reasons: list[Reason]
    execution_enabled: Literal[False]=False
    external_delivery_enabled: Literal[False]=False
    next_eligible_at: None=None


class IntervalInput(Contract):
    interval_seconds: PublicInterval


class MonitoringReadiness:
    def __init__(self,auth):self.auth=auth

    @contextmanager
    def authenticated(self,token):
        with session_scope(build_session_factory(self.auth.engine)) as session:
            session.execute(text('SET TRANSACTION READ ONLY'))
            session.execute(text("SET LOCAL statement_timeout='3s'"))
            principal=self.auth.authenticate_in_session(session,token)
            yield session,principal.account.id
            self.auth.authenticate_in_session(session,token)

    @staticmethod
    def _stream(session,product):
        if product.simulated or product.namespace!='amazon-in':raise not_found()
        provider='amazon-scraper-api' if product.delivery_region=='GENERAL' else 'clair'
        baseline='asa-general-provider-receipt-v1' if provider=='amazon-scraper-api' else 'clair-pin-provider-receipt-v1'
        rows=session.scalars(select(ObservationStream).where(ObservationStream.product_id==product.id,
            ObservationStream.provider_id==provider,ObservationStream.baseline_version==baseline).limit(2)).all()
        if len(rows)!=1:raise AuthFailure(503,'Saved monitoring context is unavailable.')
        scope=history_scope(product,rows[0],PrivateNativeOrigin.NATIVE_HTTPS)
        if (provider=='clair' and scope.context.tracking.pin is None or
                provider=='amazon-scraper-api' and scope.context.tracking.pin is not None):raise not_found()
        return rows[0],scope

    @staticmethod
    def _receipts(session,owner,subscription,product,stream,scope):
        probe=session.scalars(select(StockCheckAttempt.id).where(StockCheckAttempt.stream_id==stream.id)
            .order_by(StockCheckAttempt.stream_sequence).limit(501)).all()
        if len(probe)>500:raise AuthFailure(413,'Saved receipt snapshot exceeds the readiness work limit.')
        rows=session.execute(select(StockCheckAttempt).join(RealCheckJob,StockCheckAttempt.real_job_id==RealCheckJob.id)
            .join(Authorization,Authorization.job_id==RealCheckJob.id).where(StockCheckAttempt.stream_id==stream.id,
                RealCheckJob.kind=='PROVIDER_EXECUTION',RealCheckJob.source_origin=='NATIVE_HTTPS',
                Authorization.owner_id==owner,Authorization.subscription_id==subscription.id,
                Authorization.consented_at.is_not(None)).order_by(StockCheckAttempt.stream_sequence.desc())
            .limit(500).execution_options(yield_per=100))
        latest=successful=None;error=False
        try:
            for row in rows.scalars():
                point=project_history(scope,product,stream,[(row,'NATIVE_HTTPS')],through_sequence=row.stream_sequence,limit=1).points[0]
                if latest is None:latest=point.check_completed_at;error=point.availability=='UNKNOWN'
                if point.availability!='UNKNOWN' and point.observed_at is not None:
                    successful=point.check_completed_at;break
        finally:rows.close()
        return latest,successful,error

    def read(self,token,subscription_id):
        with self.authenticated(token) as (session,owner):
            sub,product=WatchlistService._owned(session,owner,subscription_id)
            stream,scope=self._stream(session,product);provider=stream.provider_id
            now=session.scalar(select(func.clock_timestamp()))
            stored=session.get(UserSettings,owner);settings=effective_settings(stored)
            control=session.get(ProviderExecutionControl,provider)
            stopped=control is None or not control.enabled
            reasons=['RECURRING_DISABLED','AUTHORIZATION_REQUIRED']
            if sub.status=='PAUSED':reasons.append('MONITORING_PAUSED')
            if settings.paused:reasons.append('ACCOUNT_PAUSED')
            if stopped:reasons.append('EMERGENCY_STOP')
            uncertain=session.scalar(select(ProviderQuotaReservation.id).where(
                ProviderQuotaReservation.provider_id==provider,ProviderQuotaReservation.state=='UNCERTAIN').limit(1)) is not None
            budget='BLOCKED'
            if uncertain:reasons.append('BILLING_UNCERTAIN')
            if provider=='amazon-scraper-api':reasons.append('ASA_LIVE_BLOCKED')
            elif not uncertain:
                try:
                    window=_active(session,provider,now)
                    if window.billing_unit!=USD_MICROS or _balance(session,window).remaining<window.unit_cost:
                        raise QuotaDenied('FREE_QUOTA_EXHAUSTED')
                    budget='VERIFIED_CAP_AVAILABLE'
                    try:_provider_idle(session,provider,now)
                    except QuotaDenied as error:
                        if error.code=='PROVIDER_RATE_LIMIT':reasons.append('RATE_LIMITED')
                        else:budget='BLOCKED'
                except QuotaDenied:pass
            if budget=='BLOCKED':reasons.append('BUDGET_BLOCKED')
            active=session.scalar(select(RealCheckJob).where(RealCheckJob.stream_id==stream.id,
                RealCheckJob.state.in_(['LEASED','INTENT'])).limit(1))
            if active is not None:
                reasons.append('STALE_LEASE' if active.lease_expires_at<=now else 'IN_FLIGHT')
            latest,successful,error=self._receipts(session,owner,sub,product,stream,scope)
            if error:reasons.append('PROVIDER_ERROR')
            result=Readiness(subscription_id=sub.id,provider=provider,asin=product.external_id,pin=scope.context.tracking.pin,
                observed_at=now,subscription_status=sub.status,account_requests_allowed=not settings.paused,
                settings_configured=stored is not None,interval_seconds=sub.check_interval_seconds,
                interval_editable=provider=='clair' and sub.status=='PAUSED',saved_due_at=sub.next_check_at,
                last_attempt_at=latest,last_successful_at=successful,provider_error=error,budget_status=budget,
                emergency_stop=stopped,reasons=reasons)
            WatchlistService._owned(session,owner,subscription_id)
        return bounded_response(result)

    def interval(self,token,subscription_id,data):
        with session_scope(build_session_factory(self.auth.engine)) as session:
            coordinate(session)
            owner=self.auth.authenticate_in_session(session,token,lock=True).account.id
            sub,product=WatchlistService._owned(session,owner,subscription_id)
            stream,_=self._stream(session,product)
            if stream.provider_id!='clair' or sub.status!='PAUSED':
                raise AuthFailure(409,'Frequency editing requires a PAUSED Clair subscription; ASA remains blocked.')
            session.scalar(select(Product.id).where(Product.id==product.id).with_for_update())
            if sub.check_interval_seconds!=data.interval_seconds:sub.check_interval_seconds=data.interval_seconds
            session.flush();self.auth.authenticate_in_session(session,token,lock=True)
            return tracking_response(sub)
