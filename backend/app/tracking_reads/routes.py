"""Disabled-by-default, authenticated, local HTTPS preview GETs only."""
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request

from ..auth.dependencies import get_runtime, require_token
from ..observations.price_history import EvidenceOrigin
from ..observations.tracking import MAX_SEQUENCE
from .policy import local_preview_allowed
from .schemas import DecisionsResponse, HistoryResponse, PreferencesResponse, StreamsResponse, SummaryResponse
from .service import TrackingReadService

router = APIRouter(prefix='/api/watchlist', tags=['local tracking preview (not live)'])


def reader(request: Request, runtime=Depends(get_runtime)):
    return TrackingReadService(runtime, preview_allowed=local_preview_allowed(request))


@router.get('/{subscription_id}/streams', response_model=StreamsResponse)
def streams(subscription_id: UUID, origin: EvidenceOrigin,
            limit: int = Query(default=20, ge=1, le=50), cursor: str | None = Query(default=None, max_length=1024),
            token: str = Depends(require_token), reads=Depends(reader)):
    return reads.streams(token, subscription_id, origin=origin, limit=limit, cursor=cursor)


@router.get('/{subscription_id}/streams/{stream_id}/summary', response_model=SummaryResponse, response_model_exclude_none=True)
def summary(subscription_id: UUID, stream_id: UUID, origin: EvidenceOrigin,
            token: str = Depends(require_token), reads=Depends(reader)):
    return reads.summary(token, subscription_id, stream_id, origin=origin)


@router.get('/{subscription_id}/streams/{stream_id}/price-history', response_model=HistoryResponse)
def history(subscription_id: UUID, stream_id: UUID, origin: EvidenceOrigin,
            limit: int = Query(default=50, ge=1, le=100), after_sequence: int = Query(default=0, ge=0, le=MAX_SEQUENCE),
            through_sequence: int | None = Query(default=None, ge=0, le=MAX_SEQUENCE),
            token: str = Depends(require_token), reads=Depends(reader)):
    return reads.history(token, subscription_id, stream_id, origin=origin, limit=limit,
        after_sequence=after_sequence, through_sequence=through_sequence)


@router.get('/{subscription_id}/streams/{stream_id}/alert-preferences', response_model=PreferencesResponse)
def preferences(subscription_id: UUID, stream_id: UUID, origin: EvidenceOrigin,
                token: str = Depends(require_token), reads=Depends(reader)):
    return reads.preferences(token, subscription_id, stream_id, origin=origin)


@router.get('/{subscription_id}/streams/{stream_id}/alert-decisions', response_model=DecisionsResponse)
def decisions(subscription_id: UUID, stream_id: UUID, origin: EvidenceOrigin,
              limit: int = Query(default=50, ge=1, le=100), after_sequence: int = Query(default=0, ge=0, le=MAX_SEQUENCE),
              through_sequence: int | None = Query(default=None, ge=0, le=MAX_SEQUENCE),
              token: str = Depends(require_token), reads=Depends(reader)):
    return reads.decisions(token, subscription_id, stream_id, origin=origin, limit=limit,
        after_sequence=after_sequence, through_sequence=through_sequence)
