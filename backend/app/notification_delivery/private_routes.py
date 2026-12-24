"""Embedding-only owner controls, secure cookie and CSRF; no dispatch endpoint."""
import json
from uuid import UUID
from typing import Literal
from fastapi import APIRouter,Depends,Request
from pydantic import StrictBool,ValidationError,AwareDatetime,Field
from ..auth.dependencies import get_runtime
from ..auth.service import AuthFailure
from ..real_checks.private_routes import private_token
from ..tracking_preferences.routes import unique_object
from ..tracking_reads.schemas import Contract,Money
from ..tracking_reads.projection import bounded_response
from .private_delivery import DeliveryPreferences

router=APIRouter(prefix='/api/notification-private',tags=['offline notification controls; never sends'])

class Choice(Contract):
    email_enabled:StrictBool
    telegram_enabled:StrictBool

class Cancel(Contract):
    cancel:StrictBool

class Preferences(Contract):
    email_enabled:bool
    telegram_enabled:bool
    revision:UUID|None

class Channel(Contract):
    preference_enabled:bool
    recipient_verified:bool
    recipient_consented:bool
    authorization_present:bool
    provenance:Literal['NONE','TEST_ONLY']
    reason:Literal['TEST_READY','CHANNEL_DISABLED','RECIPIENT_VERIFICATION_REQUIRED','OWNER_CONSENT_REQUIRED','OPERATOR_AUTHORIZATION_REQUIRED','REAL_DELIVERY_DISABLED']

class Channels(Contract):
    EMAIL:Channel
    TELEGRAM:Channel

class ProductContext(Contract):
    asin:str|None=Field(default=None,pattern=r'^[A-Z0-9]{10}$')
    pin:str|None=Field(default=None,pattern=r'^[1-9][0-9]{5}$')
    provider:Literal['clair','amazon-scraper-api','mock-stock']

class Item(Contract):
    id:UUID
    kind:Literal['RESTOCK','TARGET_PRICE']
    channel:Literal['EMAIL','TELEGRAM']
    state:Literal['PENDING','RETRY','TEST_ACCEPTED','FAILED','CANCELED']
    attempt_count:int=Field(ge=0,le=3)
    created_at:AwareDatetime
    available_at:AwareDatetime
    terminal_reason:Literal['LOCAL_TEST_ACCEPTED','AUTHORIZATION_REVOKED','PERMANENT_FAILURE','ATTEMPTS_EXHAUSTED','AMBIGUOUS']|None
    origin:Literal['OFFLINE_FIXTURE','MOCK']
    product:ProductContext
    check_completed_at:AwareDatetime|None
    price:Money|None
    can_cancel:bool

class Receipt(Contract):
    offline_only:Literal[True]=True
    external_delivery_enabled:Literal[False]=False
    preferences:Preferences

class Status(Receipt):
    real_delivery_authorized:Literal[False]=False
    channels:Channels
    items:list[Item]=Field(max_length=20)
    history_limit:Literal[20]=20
    has_more:bool

class CancelReceipt(Contract):
    offline_only:Literal[True]=True
    external_delivery_enabled:Literal[False]=False
    id:UUID
    state:Literal['CANCELED','TEST_ACCEPTED','FAILED']

async def parse(request,model):
    if request.query_params:raise AuthFailure(422,'Invalid notification request.')
    raw=bytearray()
    async for chunk in request.stream():
        if len(raw)+len(chunk)>512:raise AuthFailure(413,'Notification request exceeds safe size.')
        raw.extend(chunk)
    try:return model.model_validate(json.loads(raw.decode('utf-8'),object_pairs_hook=unique_object))
    except (ValueError,ValidationError,RecursionError):raise AuthFailure(422,'Invalid notification request.') from None

async def choice(request:Request,token=Depends(private_token)):return await parse(request,Choice)
async def cancel_choice(request:Request,token=Depends(private_token)):return await parse(request,Cancel)

@router.get('')
def status(request:Request,token=Depends(private_token),runtime=Depends(get_runtime)):
    if request.query_params:raise AuthFailure(422,'Invalid notification request.')
    return bounded_response(Status(**DeliveryPreferences(runtime).read(token)))

@router.put('/preferences')
def configure(data=Depends(choice),token=Depends(private_token),runtime=Depends(get_runtime)):
    return bounded_response(Receipt(**DeliveryPreferences(runtime).set(token,**data.model_dump())))

@router.post('/{job_id}/cancel')
def cancel(job_id:UUID,data=Depends(cancel_choice),token=Depends(private_token),runtime=Depends(get_runtime)):
    if data.cancel is not True:raise AuthFailure(422,'Explicit cancellation required.')
    return bounded_response(CancelReceipt(**DeliveryPreferences(runtime).cancel(token,job_id)))
