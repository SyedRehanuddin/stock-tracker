"""Authenticated read-only event history through a personal subscription."""
from uuid import UUID
from fastapi import APIRouter,Depends,Query
from ..auth.dependencies import get_runtime,require_token
from ..auth.service import AuthService
from .service import EventReader
from .schemas import EventsResponse
router=APIRouter(tags=['simulated restock events'])


def reader(runtime: AuthService=Depends(get_runtime)):return EventReader(runtime)


@router.get('/api/watchlist/{subscription_id}/events',response_model=EventsResponse)
def events(subscription_id: UUID,limit: int=Query(default=20,ge=1,le=100),
           cursor: str | None=Query(default=None,max_length=512),token: str=Depends(require_token),
           events: EventReader=Depends(reader)):
    return events.history(token,subscription_id,limit=limit,cursor=cursor)
