"""Embedding-only loopback HTTPS consent/history; no endpoint sends a request."""
from typing import Literal
from uuid import UUID
import json
from fastapi import APIRouter, Depends, Request, Query
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool
from ..auth.dependencies import get_runtime
from ..auth.service import AuthFailure
from ..browser.middleware import configuration
from ..observations.price_history import PrivateNativeOrigin
from ..observations.price_reader import PriceHistoryReader
from ..tracking_preferences.routes import session_token, unique_object
from ..tracking_reads.projection import bounded_response, extrema_response, point_response
from ..tracking_reads.schemas import ExtremaResponse, PointResponse
from ..watchlist.service import not_found
from .one_shot import OneShotConsent
from ..tracking_preferences.routes import payload as preference_payload, REQUEST_SCHEMA
from .private_alerts import NativeAlerts, NativePreferences, NativePreferenceReceipt, NativeDecisions
from .private_pages import NativePages, NativeHistoryPage, NativeDecisionPage, page_parameters, invalid_page

router=APIRouter(prefix='/api/watchlist',tags=['private Clair one-shot (no monitoring)'])


class NativeContext(BaseModel):
    stream_id: UUID
    asin: str = Field(pattern=r'^[A-Z0-9]{10}$')
    pin: str = Field(pattern=r'^[1-9][0-9]{5}$')
    baseline: Literal['clair-pin-provider-receipt-v1']


class NativeStreams(BaseModel):
    source_origin: Literal['NATIVE_HTTPS'] = 'NATIVE_HTTPS'
    automatic_monitoring: Literal[False] = False
    items: list[NativeContext] = Field(max_length=50)


@router.get('/{subscription_id}/clair-private/streams', response_model=NativeStreams)
def native_streams(subscription_id: UUID, request: Request, runtime=Depends(get_runtime)):
    return _native_streams(request, runtime, subscription_id)


def _native_streams(request, runtime, subscription_id):
    from sqlalchemy import select, text
    from ..database.models import ObservationStream
    from ..database.session import build_session_factory, session_scope
    from ..watchlist.service import WatchlistService
    from ..observations.price_history import history_scope
    token = private_token(request, session_token(request))
    if request.query_params: raise AuthFailure(422, 'Invalid private stream request.')
    with session_scope(build_session_factory(runtime.engine)) as session:
        session.execute(text('SET TRANSACTION READ ONLY'))
        session.execute(text("SET LOCAL statement_timeout='3s'"))
        owner = runtime.authenticate_in_session(session, token)
        _, product = WatchlistService._owned(session, owner.account.id, subscription_id)
        streams = session.scalars(select(ObservationStream).where(ObservationStream.product_id == product.id,
            ObservationStream.provider_id == 'clair', ObservationStream.baseline_version == 'clair-pin-provider-receipt-v1')
            .order_by(ObservationStream.id).limit(51)).all()
        if len(streams) > 50: raise AuthFailure(413, 'Too many private contexts.')
        items = []
        for stream in streams:
            scope = history_scope(product, stream, PrivateNativeOrigin.NATIVE_HTTPS)
            items.append(dict(stream_id=stream.id, asin=scope.identity.product_id,
                pin=scope.context.tracking.pin, baseline=scope.baseline_version))
        runtime.authenticate_in_session(session, token)
        WatchlistService._owned(session, owner.account.id, subscription_id)
        return bounded_response(NativeStreams(items=items))


def private_token(request: Request,token=Depends(session_token)):
    if request.app.state.clair_private is not True: raise not_found()
    return token


class ConsentInput(BaseModel):
    model_config=ConfigDict(extra='forbid',hide_input_in_errors=True)
    job_id: UUID


async def payload(request: Request,token=Depends(private_token)):
    if request.query_params: raise AuthFailure(422,'Invalid one-shot consent.')
    raw=bytearray()
    async for chunk in request.stream():
        if len(raw)+len(chunk)>1024: raise AuthFailure(413,'Consent request exceeds its safe size limit.')
        raw.extend(chunk)
    try: return ConsentInput.model_validate(json.loads(raw.decode('utf-8'),object_pairs_hook=unique_object))
    except (ValueError,RecursionError): raise AuthFailure(422,'Invalid one-shot consent.') from None


@router.post('/{subscription_id}/clair-private/consent')
async def consent(subscription_id: UUID,data=Depends(payload),token=Depends(private_token),runtime=Depends(get_runtime)):
    return await run_in_threadpool(OneShotConsent(runtime).set,token,subscription_id,data.job_id)


@router.delete('/{subscription_id}/clair-private/consent')
async def cancel(subscription_id: UUID,data=Depends(payload),token=Depends(private_token),runtime=Depends(get_runtime)):
    return await run_in_threadpool(OneShotConsent(runtime).set,token,subscription_id,data.job_id,enabled=False)


class NativeHistory(BaseModel):
    source_origin: Literal['NATIVE_HTTPS']='NATIVE_HTTPS'
    automatic_monitoring: Literal[False]=False
    notice: Literal['Private saved provider receipts; not continuous monitoring or independently verified source freshness.']='Private saved provider receipts; not continuous monitoring or independently verified source freshness.'
    stream_id: UUID
    asin: str
    pin: str
    baseline: str
    items: list[PointResponse]
    extrema: ExtremaResponse
    snapshot_sequence: int
    next_sequence: int | None


@router.get('/{subscription_id}/clair-private/history',response_model=NativeHistory)
async def history(request:Request, subscription_id:UUID,stream_id:UUID,
                  limit:int=Query(50,ge=1,le=100),after_sequence:int=Query(0,ge=0),
                  through_sequence:int | None=Query(None,ge=0),token=Depends(private_token),runtime=Depends(get_runtime)):
    if set(request.query_params)-{'stream_id','limit','after_sequence','through_sequence'} or len(request.query_params.multi_items())!=len(request.query_params):
        raise AuthFailure(422,'Invalid private history bounds.')
    result=await run_in_threadpool(PriceHistoryReader(runtime).history,token,subscription_id,stream_id,
        origin=PrivateNativeOrigin.NATIVE_HTTPS,limit=limit,after_sequence=after_sequence,
        through_sequence=through_sequence,max_snapshot_rows=500)
    if result.scope.provider_id!='clair' or result.scope.context.tracking.pin is None:
        raise not_found()
    return bounded_response(NativeHistory(stream_id=stream_id,asin=result.scope.identity.product_id,
        pin=result.scope.context.tracking.pin,baseline=result.scope.baseline_version,
        items=[point_response(p) for p in result.points],extrema=extrema_response(result.extrema),
        snapshot_sequence=result.snapshot_sequence,next_sequence=result.next_sequence))


@router.get('/{subscription_id}/clair-private/streams/{stream_id}/alert-preferences', response_model=NativePreferences)
def alert_preferences(request: Request, subscription_id: UUID, stream_id: UUID,
                      token=Depends(private_token), runtime=Depends(get_runtime)):
    if request.query_params: raise AuthFailure(422, 'Invalid private preference request.')
    return NativeAlerts(runtime).preferences(token, subscription_id, stream_id)


@router.put('/{subscription_id}/clair-private/streams/{stream_id}/alert-preferences', response_model=NativePreferenceReceipt,
    openapi_extra={'requestBody': {'required': True, 'content': {'application/json': {'schema': REQUEST_SCHEMA}}}})
def save_alert_preferences(subscription_id: UUID, stream_id: UUID, data=Depends(preference_payload),
                           token=Depends(private_token), runtime=Depends(get_runtime)):
    return NativeAlerts(runtime).configure(token, subscription_id, stream_id, data)


@router.get('/{subscription_id}/clair-private/streams/{stream_id}/alert-decisions', response_model=NativeDecisions)
def alert_decisions(request: Request, subscription_id: UUID, stream_id: UUID,
                    limit: int = Query(50, ge=1, le=100), after_sequence: int = Query(0, ge=0),
                    through_sequence: int | None = Query(None, ge=0),
                    token=Depends(private_token), runtime=Depends(get_runtime)):
    if set(request.query_params)-{'limit','after_sequence','through_sequence'} or len(request.query_params.multi_items())!=len(request.query_params):
        raise AuthFailure(422, 'Invalid private decision bounds.')
    return NativeAlerts(runtime).decisions(token, subscription_id, stream_id,
        limit=limit, after_sequence=after_sequence, through_sequence=through_sequence)


@router.get('/{subscription_id}/clair-private/history-pages', response_model=NativeHistoryPage)
def history_pages(request: Request, subscription_id: UUID,
                  token=Depends(private_token), runtime=Depends(get_runtime)):
    limit, cursor = page_parameters(request, history=True)
    value = request.query_params.get('stream_id', '')
    try:
        if len(value) != 36:
            raise ValueError()
        stream_id = UUID(value)
    except ValueError:
        raise invalid_page() from None
    return NativePages(runtime, cursor_key=configuration(request).csrf_key).history_page(
        token, subscription_id, stream_id, limit=limit, cursor=cursor)


@router.get('/{subscription_id}/clair-private/streams/{stream_id}/alert-decision-pages', response_model=NativeDecisionPage)
def alert_decision_pages(request: Request, subscription_id: UUID, stream_id: UUID,
                         token=Depends(private_token), runtime=Depends(get_runtime)):
    limit, cursor = page_parameters(request, history=False)
    return NativePages(runtime, cursor_key=configuration(request).csrf_key).decision_page(
        token, subscription_id, stream_id, limit=limit, cursor=cursor)
