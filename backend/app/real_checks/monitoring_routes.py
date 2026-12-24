"""Explicit private readiness routes; never an execution/worker/delivery API."""
import json
from uuid import UUID
from fastapi import APIRouter,Depends,Request
from pydantic import ValidationError
from ..auth.dependencies import get_runtime
from ..auth.service import AuthFailure
from ..settings.schemas import TrackingResponse
from ..tracking_preferences.routes import unique_object
from ..tracking_reads.projection import bounded_response
from .private_routes import private_token
from .monitoring_readiness import MonitoringReadiness,Readiness,IntervalInput
from .monitoring_policy import Scenario,Simulation,simulate

router=APIRouter(prefix='/api/monitoring-private',tags=['private monitoring readiness (no execution)'])


@router.get('/subscriptions/{subscription_id}',response_model=Readiness)
def readiness(request:Request,subscription_id:UUID,token=Depends(private_token),runtime=Depends(get_runtime)):
    if request.query_params:raise AuthFailure(422,'Invalid readiness request.')
    return MonitoringReadiness(runtime).read(token,subscription_id)


async def interval_body(request:Request,token=Depends(private_token)):
    if request.query_params:raise AuthFailure(422,'Invalid frequency request.')
    raw=bytearray()
    async for chunk in request.stream():
        if len(raw)+len(chunk)>1024:raise AuthFailure(413,'Frequency request exceeds its safe size limit.')
        raw.extend(chunk)
    try:return IntervalInput.model_validate(json.loads(raw.decode('utf-8'),object_pairs_hook=unique_object))
    except (ValueError,ValidationError,RecursionError):raise AuthFailure(422,'Invalid saved frequency.') from None


@router.put('/subscriptions/{subscription_id}/interval',response_model=TrackingResponse,
    openapi_extra={'requestBody':{'required':True,'content':{'application/json':{'schema':IntervalInput.model_json_schema()}}}})
def interval(subscription_id:UUID,data=Depends(interval_body),token=Depends(private_token),runtime=Depends(get_runtime)):
    return MonitoringReadiness(runtime).interval(token,subscription_id,data)


@router.get('/simulation',response_model=Simulation)
def simulation(request:Request,scenario:Scenario=Scenario.READY,token=Depends(private_token),runtime=Depends(get_runtime)):
    if set(request.query_params)-{'scenario'} or len(request.query_params.multi_items())!=len(request.query_params):
        raise AuthFailure(422,'Invalid fictional simulation.')
    with MonitoringReadiness(runtime).authenticated(token):return bounded_response(simulate(scenario))
