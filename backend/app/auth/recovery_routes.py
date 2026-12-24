"""Same-origin cookie/CSRF proof endpoints; production delivery is unconditionally off."""
import json
from fastapi import APIRouter, Depends, Request, Response
from pydantic import ValidationError
from ..browser.security import clear_cookies
from ..tracking_preferences.routes import unique_object
from .dependencies import get_runtime, require_token
from .routes import peer
from .recovery import RecoveryService
from .recovery_schemas import EmptyInput, RecoveryRequest, ResetInput, VerificationInput, VerificationStatus, RecoveryAccepted
from .service import AuthFailure

router = APIRouter(prefix='/api/browser/auth', tags=['offline account verification and recovery'])


def request_schema(model):
    return {'requestBody': {'required': True, 'content': {'application/json': {'schema': model.model_json_schema()}}}}


def service(request: Request, runtime=Depends(get_runtime)):
    return RecoveryService(runtime, request.app.state.recovery_transport)


def body(model):
    async def parse(request: Request):
        if request.query_params: raise AuthFailure(422, 'Invalid account proof request.')
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > 4096: raise AuthFailure(413, 'Account proof request exceeds its safe size limit.')
            raw.extend(chunk)
        try: return model.model_validate(json.loads(raw.decode('utf-8'), object_pairs_hook=unique_object))
        except (ValueError, RecursionError, ValidationError):
            raise AuthFailure(422, 'Invalid account proof request.') from None
    return parse


@router.get('/verification', response_model=VerificationStatus)
def status(request: Request, token=Depends(require_token), recovery=Depends(service)):
    if request.query_params: raise AuthFailure(422, 'Invalid account proof request.')
    return recovery.status(token)


@router.post('/verification/request', status_code=202, response_model=RecoveryAccepted, openapi_extra=request_schema(EmptyInput))
def request_verification(request: Request, data=Depends(body(EmptyInput)), token=Depends(require_token), recovery=Depends(service)):
    return recovery.request_verification(token, peer(request))


@router.post('/verification/confirm', response_model=VerificationStatus, openapi_extra=request_schema(VerificationInput))
def confirm(request: Request, data=Depends(body(VerificationInput)), token=Depends(require_token), recovery=Depends(service)):
    return recovery.confirm(token, data.token.get_secret_value(), peer(request))


@router.post('/recovery/request', status_code=202, response_model=RecoveryAccepted, openapi_extra=request_schema(RecoveryRequest))
def request_reset(request: Request, data=Depends(body(RecoveryRequest)), recovery=Depends(service)):
    return recovery.request_reset(data.email, peer(request))


@router.post('/recovery/reset', status_code=204, openapi_extra=request_schema(ResetInput))
def reset(request: Request, data=Depends(body(ResetInput)), recovery=Depends(service)):
    recovery.reset(data.email, data.token.get_secret_value(), data.new_password.get_secret_value(), peer(request))
    response = Response(status_code=204)
    clear_cookies(response)
    return response
