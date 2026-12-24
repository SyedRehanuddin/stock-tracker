"""Authenticated read-only observations; no public execution trigger."""
from uuid import UUID
from fastapi import APIRouter,Depends,Query
from ..auth.dependencies import get_runtime,require_token
from ..auth.service import AuthService
from .schemas import HistoryResponse,LatestResponse
from .service import ObservationReader

router=APIRouter(tags=['simulated observations'])


def reader(runtime: AuthService=Depends(get_runtime)):return ObservationReader(runtime)


@router.get('/api/watchlist/{subscription_id}/latest-check',response_model=LatestResponse)
def latest(subscription_id: UUID,token: str=Depends(require_token),observations: ObservationReader=Depends(reader)):
    return observations.latest(token,subscription_id)


@router.get('/api/watchlist/{subscription_id}/history',response_model=HistoryResponse)
def history(subscription_id: UUID,limit: int=Query(default=20,ge=1,le=100),
            cursor: str | None=Query(default=None,max_length=512),token: str=Depends(require_token),
            observations: ObservationReader=Depends(reader)):
    return observations.history(token,subscription_id,limit=limit,cursor=cursor)
