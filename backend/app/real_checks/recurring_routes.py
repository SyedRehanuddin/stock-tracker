"""Owner consent/status only. No HTTP dispatch, plan provisioning or worker API."""
import json
from typing import Literal
from uuid import UUID
from fastapi import APIRouter,Depends,Request
from pydantic import AwareDatetime,Field,StrictBool,ValidationError
from sqlalchemy import select,func
from ..auth.dependencies import get_runtime
from ..auth.service import AuthFailure
from ..tracking_preferences.routes import unique_object
from ..tracking_reads.schemas import Contract
from ..tracking_reads.projection import bounded_response
from ..watchlist.service import WatchlistService,not_found
from .private_routes import private_token
from .monitoring_readiness import MonitoringReadiness
from .controlled_recurring import RecurringConsent,state_in_session
from .recurring_models import MonitoringGrant,MonitoringGrantJob

router=APIRouter(prefix='/api/monitoring-private/subscriptions',tags=['offline recurring consent; no execution'])

class GrantItem(Contract):
    id:UUID
    state:Literal['REVOKED','EXPIRED','CONSENT_REQUIRED','IN_FLIGHT','READY','EXHAUSTED','BUDGET_BLOCKED','WAITING','EXPIRING','RATE_LIMITED','BLOCKED','FAILED']
    expires_at:AwareDatetime
    consented_at:AwareDatetime|None
    revoked_at:AwareDatetime|None
    max_checks:int=Field(ge=1,le=3)
    admitted_checks:int=Field(ge=0,le=3)
    interval_seconds:int=Field(ge=90,le=300)
    max_debit_micro_usd:int=Field(ge=1,le=34500)
    next_candidate_at:AwareDatetime|None

class Lifecycle(Contract):
    subscription_id:UUID
    asin:str=Field(pattern=r'^[A-Z0-9]{10}$')
    pin:str|None
    provider:Literal['clair','amazon-scraper-api']
    offline_only:Literal[True]=True
    lifecycle_available:bool
    live_execution_enabled:Literal[False]=False
    external_delivery_enabled:Literal[False]=False
    reason:Literal['OFFLINE_TEST_ONLY','ASA_BLOCKED','TEST_TARGET_REQUIRED']
    items:list[GrantItem]=Field(max_length=5)


def available(runtime):return runtime.engine.url.database=='stocktracker_v2_test'


def grant_items(session,grants):
    if len(grants)>5:raise AuthFailure(413,'Plan history exceeds the local display limit.')
    now=session.scalar(select(func.clock_timestamp()))
    items=[]
    for g in grants:
        state,next_at=state_in_session(session,g,now,read_only=True)
        used=session.scalar(select(func.count()).select_from(MonitoringGrantJob).where(MonitoringGrantJob.grant_id==g.id))
        items.append(dict(id=g.id,state=state,expires_at=g.expires_at,consented_at=g.consented_at,
            revoked_at=g.revoked_at,max_checks=g.max_checks,admitted_checks=used,interval_seconds=g.interval_seconds,
            max_debit_micro_usd=g.max_checks*g.unit_cost,next_candidate_at=next_at))
    return items


@router.get('/{subscription_id}/recurring',response_model=Lifecycle)
def status(request:Request,subscription_id:UUID,token=Depends(private_token),runtime=Depends(get_runtime)):
    if request.query_params:raise AuthFailure(422,'Invalid offline lifecycle request.')
    with MonitoringReadiness(runtime).authenticated(token) as (session,owner):
        sub,product=WatchlistService._owned(session,owner,subscription_id)
        stream,_=MonitoringReadiness._stream(session,product)
        enabled=available(runtime) and stream.provider_id=='clair'
        items=[]
        if enabled:
            grants=session.scalars(select(MonitoringGrant).where(MonitoringGrant.owner_id==owner,
                MonitoringGrant.subscription_id==sub.id,MonitoringGrant.stream_id==stream.id,
                MonitoringGrant.source_origin=='OFFLINE_FIXTURE')
                .order_by(MonitoringGrant.approved_at.desc(),MonitoringGrant.id).limit(6)).all()
            items=grant_items(session,grants)
        result=dict(subscription_id=sub.id,asin=product.external_id,pin=product.delivery_region[4:] if stream.provider_id=='clair' else None,
            provider=stream.provider_id,offline_only=True,lifecycle_available=enabled,live_execution_enabled=False,
            external_delivery_enabled=False,reason='OFFLINE_TEST_ONLY' if enabled else 'ASA_BLOCKED' if stream.provider_id!='clair' else 'TEST_TARGET_REQUIRED',items=items)
    return bounded_response(Lifecycle(**result))


class Choice(Contract):
    enabled:StrictBool


async def body(request:Request,token=Depends(private_token)):
    if request.query_params:raise AuthFailure(422,'Invalid offline consent request.')
    raw=bytearray()
    async for chunk in request.stream():
        if len(raw)+len(chunk)>512:raise AuthFailure(413,'Offline consent exceeds its safe size limit.')
        raw.extend(chunk)
    try:return Choice.model_validate(json.loads(raw.decode('utf-8'),object_pairs_hook=unique_object))
    except (ValueError,ValidationError,RecursionError):raise AuthFailure(422,'Invalid explicit offline consent.') from None


@router.put('/{subscription_id}/recurring/{grant_id}')
def consent(subscription_id:UUID,grant_id:UUID,data=Depends(body),token=Depends(private_token),runtime=Depends(get_runtime)):
    if not available(runtime):
        with MonitoringReadiness(runtime).authenticated(token) as (session,owner):WatchlistService._owned(session,owner,subscription_id)
        raise AuthFailure(503,'Recurring consent is restricted to isolated offline test plans. Live monitoring stays PAUSED.')
    return RecurringConsent(runtime).set(token,subscription_id,grant_id,enabled=data.enabled)


class NativeLifecycle(Lifecycle):
    provider:Literal['clair']='clair'
    pin:str=Field(pattern=r'^[1-9][0-9]{5}$')
    offline_only:Literal[False]=False
    source_origin:Literal['NATIVE_HTTPS']='NATIVE_HTTPS'
    automatic_monitoring:Literal[False]=False
    lifecycle_available:Literal[True]=True
    reason:Literal['NATIVE_PILOT_ONLY']='NATIVE_PILOT_ONLY'


@router.get('/{subscription_id}/native-recurring',response_model=NativeLifecycle)
def native_status(request:Request,subscription_id:UUID,token=Depends(private_token),runtime=Depends(get_runtime)):
    if request.query_params:raise AuthFailure(422,'Invalid native plan request.')
    with MonitoringReadiness(runtime).authenticated(token) as (session,owner):
        sub,product=WatchlistService._owned(session,owner,subscription_id)
        stream,_=MonitoringReadiness._stream(session,product)
        if stream.provider_id!='clair':raise not_found()
        grants=session.scalars(select(MonitoringGrant).where(MonitoringGrant.owner_id==owner,
            MonitoringGrant.subscription_id==sub.id,MonitoringGrant.stream_id==stream.id,
            MonitoringGrant.source_origin=='NATIVE_HTTPS')
            .order_by(MonitoringGrant.approved_at.desc(),MonitoringGrant.id).limit(6)).all()
        result=NativeLifecycle(subscription_id=sub.id,asin=product.external_id,pin=product.delivery_region[4:],
            items=grant_items(session,grants))
    return bounded_response(result)


@router.put('/{subscription_id}/native-recurring/{grant_id}')
def native_consent(subscription_id:UUID,grant_id:UUID,data=Depends(body),token=Depends(private_token),runtime=Depends(get_runtime)):
    return RecurringConsent(runtime).set(token,subscription_id,grant_id,enabled=data.enabled,native=True)
