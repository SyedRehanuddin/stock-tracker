"""Embedding-only ASA owner admission/consent/history; no endpoint dispatches."""
import json
from uuid import UUID
from typing import Literal
from fastapi import APIRouter, Depends, Query, Request
from pydantic import Field, field_validator
from sqlalchemy import select, text
from starlette.concurrency import run_in_threadpool

from ..auth.dependencies import get_runtime
from ..auth.service import AuthFailure
from ..database.models import ObservationStream
from ..database.session import build_session_factory, session_scope
from ..observations.price_history import PrivateNativeOrigin
from ..observations.price_reader import PriceHistoryReader
from ..products.normalization import normalize_amazon_in_product
from ..tracking_preferences.routes import session_token, unique_object
from ..tracking_reads.projection import extrema_response, point_response
from ..watchlist.routes import service as watchlist_service
from ..watchlist.schemas import StrictInput, EntryResponse, normalize_label
from ..watchlist.service import WatchlistService, not_found
from .asa_one_shot import PROVIDER, BASELINE, ASAConsent
from .private_routes import ConsentInput

router=APIRouter(prefix='/api/watchlist',tags=['private ASA one-shot (no monitoring)'])


class ASAEntry(StrictInput):
    input: str=Field(min_length=1,max_length=2048)
    country: Literal['in']
    label: str | None=None
    _label=field_validator('label')(normalize_label)

    @field_validator('input')
    @classmethod
    def identity(cls,value):return normalize_amazon_in_product(value).identity.product_id


def private_token(request:Request,token=Depends(session_token)):
    if request.app.state.asa_private is not True:raise not_found()
    return token


async def body(request,model):
    if request.query_params:raise AuthFailure(422,'Invalid private ASA request.')
    raw=bytearray()
    async for chunk in request.stream():
        if len(raw)+len(chunk)>4096:raise AuthFailure(413,'Private ASA request exceeds its safe size limit.')
        raw.extend(chunk)
    try:return model.model_validate(json.loads(raw.decode('utf-8'),object_pairs_hook=unique_object))
    except (ValueError,RecursionError):raise AuthFailure(422,'Invalid private ASA request.') from None


async def product_body(request:Request,token=Depends(private_token)):return await body(request,ASAEntry)
async def consent_body(request:Request,token=Depends(private_token)):return await body(request,ConsentInput)


def bounded_response(value):
    if len(json.dumps(value,separators=(',',':')).encode('utf-8'))>131072:
        raise AuthFailure(503,'Private ASA response exceeds its safe size limit.')
    return value


@router.post('/asa-private/products',response_model=EntryResponse,status_code=201)
async def onboard(data=Depends(product_body),token=Depends(private_token),watchlist=Depends(watchlist_service)):
    return await run_in_threadpool(watchlist.add_asa,token,data)


@router.get('/{subscription_id}/asa-private/streams')
def streams(subscription_id:UUID,request:Request,token=Depends(private_token),runtime=Depends(get_runtime)):
    if request.query_params:raise AuthFailure(422,'Invalid private ASA request.')
    with session_scope(build_session_factory(runtime.engine)) as session:
        session.execute(text('SET TRANSACTION READ ONLY'))
        session.execute(text("SET LOCAL statement_timeout='3s'"))
        owner=runtime.authenticate_in_session(session,token).account.id
        _,product=WatchlistService._owned(session,owner,subscription_id)
        rows=session.scalars(select(ObservationStream).where(ObservationStream.product_id==product.id,
            ObservationStream.provider_id==PROVIDER,ObservationStream.baseline_version==BASELINE,
            ObservationStream.tracking_context=='GENERAL').order_by(ObservationStream.id).limit(51)).all()
        if len(rows)>50:raise AuthFailure(413,'Too many private ASA contexts.')
        runtime.authenticate_in_session(session,token);WatchlistService._owned(session,owner,subscription_id)
        return bounded_response({'source_origin':'NATIVE_HTTPS','automatic_monitoring':False,'delivery_location':'UNVERIFIED',
            'items':[{'stream_id':str(row.id),'asin':row.external_id,'baseline':BASELINE,'context':'GENERAL'} for row in rows]})


@router.post('/{subscription_id}/asa-private/consent')
async def consent(subscription_id:UUID,data=Depends(consent_body),token=Depends(private_token),runtime=Depends(get_runtime)):
    return await run_in_threadpool(ASAConsent(runtime).set,token,subscription_id,data.job_id)


@router.delete('/{subscription_id}/asa-private/consent')
async def cancel(subscription_id:UUID,data=Depends(consent_body),token=Depends(private_token),runtime=Depends(get_runtime)):
    return await run_in_threadpool(ASAConsent(runtime).set,token,subscription_id,data.job_id,enabled=False)


@router.get('/{subscription_id}/asa-private/history')
async def history(request:Request,subscription_id:UUID,stream_id:UUID,
        limit:int=Query(50,ge=1,le=100),after_sequence:int=Query(0,ge=0),
        through_sequence:int | None=Query(None,ge=0),token=Depends(private_token),runtime=Depends(get_runtime)):
    if (set(request.query_params)-{'stream_id','limit','after_sequence','through_sequence'}
            or len(request.query_params.multi_items())!=len(request.query_params)):
        raise AuthFailure(422,'Invalid private ASA history bounds.')
    result=await run_in_threadpool(PriceHistoryReader(runtime).history,token,subscription_id,stream_id,
        origin=PrivateNativeOrigin.NATIVE_HTTPS,limit=limit,after_sequence=after_sequence,
        through_sequence=through_sequence,max_snapshot_rows=500)
    if (result.scope.provider_id!=PROVIDER or result.scope.context.tracking.pin is not None
            or result.scope.baseline_version!=BASELINE):raise not_found()
    return bounded_response({'source_origin':'NATIVE_HTTPS','automatic_monitoring':False,'delivery_location':'UNVERIFIED',
        'notice':'Private saved provider receipts; not continuous monitoring or independently verified source freshness.',
        'stream_id':str(stream_id),'asin':result.scope.identity.product_id,'baseline':BASELINE,
        'items':[point_response(p).model_dump(mode='json') for p in result.points],
        'extrema':extrema_response(result.extrema).model_dump(mode='json'),
        'snapshot_sequence':result.snapshot_sequence,'next_sequence':result.next_sequence})
