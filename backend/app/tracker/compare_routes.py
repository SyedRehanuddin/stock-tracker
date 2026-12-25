"""Follow one product at both shops. The person pastes the second link, sees what it is, and says that it is the same."""
from datetime import timedelta
from decimal import Decimal
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select, text, update

from ..auth.dependencies import require_token
from ..auth.service import AuthFailure
from ..database.base import utc_now
from . import compare, limits, shops
from .checker import Checker
from .models import TrackerDetail, TrackerItem, TrackerShare, TrackerWatch
from .routes import (
    ADD_LOCK, Body, PricePoint, ProductView, Service, as_points, both, look, my_codes, named, new_item, owned, product_code, room_for,
    saved_prices, service, views,
)

router = APIRouter(prefix='/api/tracker/products/{watch_id}/shops', tags=['two shops'])
READ_LATELY = timedelta(hours=24)  # Good enough to recognise a product, so no check is spent.


class Link(Body):
    product: str = Field(min_length=1, max_length=2048)


class Same(Body):
    asin: str = Field(pattern=f'^(?:{shops.CODE.pattern})$')


class Found(BaseModel):
    """What the second link leads to, before it is joined."""
    asin: str
    url: str
    name: str | None
    image_url: str | None
    price: Decimal | None
    available: bool | None
    chosen: list[tuple[str, str]] = []
    doubts: list[str] = []
    followed: bool  # On this person's list as a product of its own. Joining makes them one.


class Line(BaseModel):
    asin: str
    points: list[PricePoint]


def lines(session, items):
    return [Line(asin=item.asin, points=as_points(saved_prices(session, item))) for item in items]


def joinable(session, user_id, watch, item, asin):
    """Raises unless this code can become the second shop. Returns the person's own watch of it, if there is one."""
    if watch.other_id is not None:
        raise AuthFailure(409, 'This product already has both shops. Remove one of them first.')
    if shops.is_flipkart(asin) == shops.is_flipkart(item.asin):
        here = shops.shop(item.asin)
        raise AuthFailure(422, f'That is another {here} link. Paste the one from {"Amazon" if here == "Flipkart" else "Flipkart"}.')
    if asin not in my_codes(session, user_id):
        return None
    alone = session.scalar(select(TrackerWatch).join(TrackerItem, TrackerItem.id == TrackerWatch.item_id)
        .where(TrackerWatch.user_id == user_id, TrackerItem.asin == asin, TrackerWatch.other_id.is_(None)).with_for_update(of=TrackerWatch))
    if alone is None:
        raise AuthFailure(409, 'You already compare that one with another product.')
    return alone


@router.post('/find', response_model=Found)
def find(watch_id: UUID, data: Link, token: str = Depends(require_token), tracker: Service = Depends(service)):
    """Read the product behind the second link. Nothing is joined yet."""
    with tracker.scope() as session:  # Sign-in first: only members can make the server open a short link.
        owned(session, tracker.user(session, token), watch_id)
    asin = product_code(data.product)
    with tracker.scope() as session:
        session.execute(text('SELECT pg_advisory_xact_lock(:key)'), {'key': ADD_LOCK})
        user_id = tracker.user(session, token, lock=True)
        watch, item = owned(session, user_id, watch_id)
        asin = named(session, asin, my_codes(session, user_id))
        joinable(session, user_id, watch, item, asin)
        room_for(session, asin)
        today = f'{utc_now():%Y-%m-%d}'
        other = session.scalar(select(TrackerItem).where(TrackerItem.asin == asin))
        unread = other is None or other.checked_at is None or other.checked_at < utc_now() - READ_LATELY
        if unread and not limits.take(session, f'compare:{user_id}:{today}', limits.COMPARE_PER_DAY):
            raise AuthFailure(429, f'You can look up {limits.COMPARE_PER_DAY} products to compare each day.')
        if unread and not limits.take(session, f'check-now:all:{today}', limits.CHECK_NOW_PER_DAY_ALL):
            raise AuthFailure(429, 'Everyone together has used up today’s free lookups. Try again tomorrow.')
        other_id = (other or new_item(session, asin)).id
    if unread:
        with tracker.client() as client:
            checker = Checker(tracker.auth.engine, client, tracker.keys(), site=tracker.site())
            failed = look(checker, other_id)
            checker.deliver()  # Someone else may have been waiting for this price.
            checker.deliver_mail()
        if failed:
            raise failed
    with tracker.scope() as session:
        user_id = tracker.user(session, token)
        watch, item = owned(session, user_id, watch_id)
        other = session.get(TrackerItem, other_id)
        saved = [found.data if (found := session.get(TrackerDetail, one.id)) else {} for one in (item, other)]
        return Found(asin=other.asin, url=shops.url(other.asin), name=other.name, image_url=other.image_url, price=other.price,
            available=other.available, chosen=saved[1].get('chosen', []), doubts=compare.doubts(item, other, [data.get('brand') for data in saved]),
            followed=joinable(session, user_id, watch, item, other.asin) is not None)


@router.post('', response_model=ProductView)
def join(watch_id: UUID, data: Same, token: str = Depends(require_token), tracker: Service = Depends(service)):
    """The person said that it is the same product."""
    with tracker.scope() as session:
        session.execute(text('SELECT pg_advisory_xact_lock(:key)'), {'key': ADD_LOCK})
        user_id = tracker.user(session, token, lock=True)
        watch, item = owned(session, user_id, watch_id)
        alone = joinable(session, user_id, watch, item, data.asin)
        other = session.scalar(select(TrackerItem).where(TrackerItem.asin == data.asin, TrackerItem.checked_at.is_not(None)))
        if other is None:
            raise AuthFailure(404, 'Paste the link of the other shop again.')
        room_for(session, other.asin)
        if alone is not None:
            watch.pin = watch.pin or alone.pin
            watch.target_price = watch.target_price if watch.target_price is not None else alone.target_price
            if session.get(TrackerShare, watch.id) is None:  # A link that was given out goes on working.
                session.execute(update(TrackerShare).where(TrackerShare.watch_id == alone.id).values(watch_id=watch.id))
            session.delete(alone)
            session.flush()
        watch.other_id = other.id
        watch.alerted_price = watch.pin_rejected_price = None
        session.flush()
        return views(session, [(watch, item)])[0]


@router.delete('/{asin}', response_model=ProductView)
def leave(watch_id: UUID, asin: str, token: str = Depends(require_token), tracker: Service = Depends(service)):
    """Stop following it at this shop. The other one stays, with the target and the public link."""
    with tracker.scope() as session:
        watch, item = owned(session, tracker.user(session, token), watch_id)
        items = both(session, watch, item)
        kept = next((one for one in items if one.asin != asin), None)
        if len(items) < 2 or asin not in [one.asin for one in items]:
            raise AuthFailure(404, 'It is not followed at that shop.')
        watch.item_id, watch.other_id = kept.id, None
        if not shops.pin_checked(kept.asin):
            watch.pin = None
        watch.alerted_price = watch.pin_rejected_price = None
        session.flush()
        return views(session, [(watch, kept)])[0]


@router.get('', response_model=list[Line])
def history(watch_id: UUID, token: str = Depends(require_token), tracker: Service = Depends(service)):
    """The prices of each shop by itself, for the graph."""
    with tracker.scope() as session:
        return lines(session, both(session, *owned(session, tracker.user(session, token), watch_id)))
