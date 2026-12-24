"""One bounded cookie/CSRF mutation, registered only on local preview apps."""
import json
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from ..auth.dependencies import get_runtime
from ..auth.service import AuthFailure, unauthorized
from ..events.tracking_preferences import TrackingAlertPreferences
from ..providers import Price
from ..tracking_reads.policy import local_preview_allowed
from ..tracking_reads.projection import bounded_response, money
from ..watchlist.service import not_found
from .schemas import PreferenceInput, PreferenceReceipt

router = APIRouter(prefix='/api/watchlist', tags=['local tracking preview (not live)'])
MAX_BODY_BYTES = 1024
# Inline the one nested model: embedded $defs references would otherwise point
# at the OpenAPI document root instead of this request schema.
REQUEST_SCHEMA = PreferenceInput.model_json_schema()
REQUEST_SCHEMA['properties']['target_price']['anyOf'][0] = REQUEST_SCHEMA.pop('$defs')['TargetMoney']


def session_token(request: Request):
    if not local_preview_allowed(request):
        raise not_found()
    # Browser middleware has already enforced source, JSON and bound CSRF on
    # this cookie. Bearer-only callers cannot skip those protections here.
    token = getattr(request.state, 'browser_token', None)
    if token is None:
        raise unauthorized()
    return token


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate member')
        result[key] = value
    return result


async def payload(request: Request, token=Depends(session_token)):
    if request.query_params:
        raise AuthFailure(422, 'Invalid preference request.')
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > MAX_BODY_BYTES:
            raise AuthFailure(413, 'Preference request exceeds its safe size limit.')
        raw.extend(chunk)
    try:
        value = json.loads(raw.decode('utf-8'), object_pairs_hook=unique_object)
        return PreferenceInput.model_validate(value)
    except (ValueError, ValidationError, RecursionError):
        raise AuthFailure(422, 'Invalid preference request.') from None


@router.put('/{subscription_id}/streams/{stream_id}/alert-preferences', response_model=PreferenceReceipt,
    openapi_extra={'requestBody': {'required': True, 'content': {'application/json': {
        'schema': REQUEST_SCHEMA}}}})
async def configure(subscription_id: UUID, stream_id: UUID, data=Depends(payload),
                    token=Depends(session_token), runtime=Depends(get_runtime)):
    target = Price(data.target_price.amount, 'INR', False) if data.target_price is not None else None
    result = await run_in_threadpool(TrackingAlertPreferences(runtime).configure,
        token, subscription_id, stream_id, target=target, restock_enabled=data.restock_enabled)
    return bounded_response(PreferenceReceipt(subscription_id=subscription_id, stream_id=stream_id,
        revision=result.revision, target_price=money(target), restock_enabled=result.restock_enabled,
        baseline_sequence=result.baseline_sequence))
