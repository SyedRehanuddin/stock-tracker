"""Authenticated saved INTERNAL history; no enqueue/send/retry endpoints."""
from fastapi import APIRouter,Depends,Query
from ..auth.dependencies import get_runtime,require_token
from .service import NotificationReader
from .schemas import NotificationsResponse
router=APIRouter(tags=['internal notifications'])


@router.get('/api/notifications',response_model=NotificationsResponse)
def notifications(limit: int=Query(default=20,ge=1,le=100),token: str=Depends(require_token),runtime=Depends(get_runtime)):
    return NotificationReader(runtime).history(token,limit=limit)
