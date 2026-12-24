"""Public fictional catalog and authenticated, owner-scoped watchlists."""
from uuid import UUID
import json
from fastapi import APIRouter,Depends,Request,Response
from ..auth.dependencies import ROOT,get_runtime,require_token
from ..auth.service import AuthService
from ..auth.service import AuthFailure
from .catalog import catalog
from .config import WatchlistSettings
from .schemas import AddEntry,AmazonEntry,CatalogItem,EntryResponse,LabelUpdate,WatchlistResponse
from .service import WatchlistService
from ..settings.schemas import TrackingPatch,TrackingResponse

router=APIRouter(tags=['watchlists'])


def service(request: Request,runtime: AuthService=Depends(get_runtime)):
    return WatchlistService(runtime,lambda:request.app.state.watchlist_settings or WatchlistSettings.from_environment(env_file=ROOT/'.env'))


@router.get('/api/mock-catalog',response_model=list[CatalogItem])
def mock_catalog():
    return catalog()


@router.post('/api/watchlist',response_model=EntryResponse,status_code=201)
def add(data: AddEntry,token: str=Depends(require_token),watchlist: WatchlistService=Depends(service)):
    return watchlist.add(token,data)


@router.get('/api/watchlist',response_model=WatchlistResponse)
def list_entries(token: str=Depends(require_token),watchlist: WatchlistService=Depends(service)):
    return watchlist.list(token)


def unique_fields(pairs):
    result={}
    for key,value in pairs:
        if key in result:raise ValueError('Duplicate field')
        result[key]=value
    return result


async def amazon_payload(request: Request,token: str=Depends(require_token)):
    if request.query_params or request.headers.get('content-type','').split(';')[0].strip().lower()!='application/json':
        raise AuthFailure(422,'Invalid request.')
    raw=bytearray()
    async for chunk in request.stream():
        if len(raw)+len(chunk)>16384:
            raise AuthFailure(413,'Product request exceeds its safe size limit.')
        raw.extend(chunk)
    try:
        return AmazonEntry.model_validate(json.loads(raw.decode('utf-8'),object_pairs_hook=unique_fields))
    except (ValueError,RecursionError):
        raise AuthFailure(422,'Invalid request.') from None


@router.post('/api/watchlist/amazon',response_model=EntryResponse,status_code=201,
    openapi_extra={'requestBody': {'required': True, 'content': {'application/json': {'schema': AmazonEntry.model_json_schema()}}}})
def add_amazon(data: AmazonEntry=Depends(amazon_payload),token: str=Depends(require_token),watchlist: WatchlistService=Depends(service)):
    return watchlist.add_amazon(token,data)


@router.get('/api/watchlist/{subscription_id}',response_model=EntryResponse)
def get_entry(subscription_id: UUID,token: str=Depends(require_token),watchlist: WatchlistService=Depends(service)):
    return watchlist.get(token,subscription_id)


@router.patch('/api/watchlist/{subscription_id}',response_model=EntryResponse)
def rename(subscription_id: UUID,data: LabelUpdate,token: str=Depends(require_token),watchlist: WatchlistService=Depends(service)):
    return watchlist.rename(token,subscription_id,data)


@router.get('/api/watchlist/{subscription_id}/tracking',response_model=TrackingResponse)
def read_tracking(subscription_id: UUID,token: str=Depends(require_token),watchlist: WatchlistService=Depends(service)):
    return watchlist.get_tracking(token,subscription_id)


@router.patch('/api/watchlist/{subscription_id}/tracking',response_model=TrackingResponse)
def update_tracking(subscription_id: UUID,data: TrackingPatch,token: str=Depends(require_token),watchlist: WatchlistService=Depends(service)):
    return watchlist.update_tracking(token,subscription_id,data)


@router.delete('/api/watchlist/{subscription_id}',status_code=204)
def remove(subscription_id: UUID,token: str=Depends(require_token),watchlist: WatchlistService=Depends(service)):
    watchlist.remove(token,subscription_id)
    return Response(status_code=204)
