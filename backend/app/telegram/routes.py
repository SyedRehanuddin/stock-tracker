"""Owner-only preparation/status/consent/revoke. No trusted update endpoint."""
from fastapi import APIRouter,Depends
from ..auth.dependencies import get_runtime,require_token
from .schemas import EmptyInput,ConsentInput
from .service import TelegramService

router=APIRouter(prefix='/api/telegram',tags=['optional Telegram foundation'])


@router.post('/link/start')
def start(data: EmptyInput,token: str=Depends(require_token),runtime=Depends(get_runtime)):
    return TelegramService(runtime).start(token)


@router.get('/link/status')
def status(token: str=Depends(require_token),runtime=Depends(get_runtime)):
    return TelegramService(runtime).status(token)


@router.post('/link/revoke')
def revoke(data: EmptyInput,token: str=Depends(require_token),runtime=Depends(get_runtime)):
    return TelegramService(runtime).revoke(token)


@router.post('/consent')
def consent(data: ConsentInput,token: str=Depends(require_token),runtime=Depends(get_runtime)):
    return TelegramService(runtime).consent(token,data.enabled)
