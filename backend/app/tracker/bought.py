"""Products a person has bought: what they paid, how good that price was, and whether it got cheaper soon after."""
from datetime import datetime, timedelta
from decimal import Decimal
from uuid import UUID

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from ..auth.dependencies import require_token
from ..auth.service import AuthFailure
from ..database.base import utc_now
from . import compare, cutouts, limits, shops
from .models import TrackerItem, TrackerPurchase
from .routes import Body, Service, all_details, both, owned, service, target_price

router = APIRouter(prefix='/api/tracker', tags=['tracker'])


class Paid(Body):
    paid: str = Field(min_length=1, max_length=20)


class Bought(Paid):
    asin: str | None = Field(default=None, max_length=33)  # At which of the two shops. Without it, the better one now.


class Purchase(BaseModel):
    id: UUID
    asin: str
    url: str
    name: str | None
    image_url: str | None
    cutout: str | None = None  # The address of the same product without its background
    paid: Decimal
    bought_at: datetime
    # From the prices we had saved on that day. No usual price before two weeks of them.
    usual: Decimal | None
    lowest: Decimal | None
    highest: Decimal | None
    days: int
    price: Decimal | None  # Now, or at the last check
    available: bool | None
    checked_at: datetime | None
    follow_until: datetime | None


def amount(words):
    try:
        found = target_price(words)
    except AuthFailure:
        found = None
    if found is None:
        raise AuthFailure(422, 'Write what you paid as an amount, such as 4000.')
    return found


def views(session, rows):
    cut = cutouts.addresses(session, [item for _, item in rows])
    return [view(bought, item, cut.get(item.id)) for bought, item in rows]


def view(bought, item, cutout):
    return Purchase(id=bought.id, asin=item.asin, url=shops.url(item.asin), name=item.name, image_url=item.image_url, cutout=cutout,
        paid=bought.paid, bought_at=bought.created_at, usual=bought.usual, lowest=bought.lowest, highest=bought.highest,
        days=bought.days, price=item.price, available=item.available, checked_at=item.checked_at, follow_until=bought.follow_until)


def mine(session, user_id, purchase_id):
    row = session.execute(select(TrackerPurchase, TrackerItem).join(TrackerItem, TrackerItem.id == TrackerPurchase.item_id)
        .where(TrackerPurchase.id == purchase_id, TrackerPurchase.user_id == user_id)).one_or_none()
    if row is None:
        raise AuthFailure(404, 'This purchase is no longer on your list.')
    return row


@router.post('/products/{watch_id}/bought', response_model=Purchase, status_code=201)
def buy(watch_id: UUID, data: Bought, token: str = Depends(require_token), tracker: Service = Depends(service)):
    """Move a product from the watched ones to the bought ones, which frees its place."""
    paid = amount(data.paid)
    with tracker.scope() as session:
        user_id = tracker.user(session, token, lock=True)
        watch, item = owned(session, user_id, watch_id)
        now, his = utc_now(), TrackerPurchase.user_id == user_id
        if session.scalar(select(func.count()).select_from(TrackerPurchase).where(his)) >= limits.BOUGHT_PER_USER:
            raise AuthFailure(409, f'The list holds {limits.BOUGHT_PER_USER} purchases. Remove an old one first.')
        # Each followed purchase costs checks like a watched product, so there are as many at once.
        followed = session.scalar(select(func.count()).select_from(TrackerPurchase).where(his, TrackerPurchase.follow_until > now))
        items = both(session, watch, item)
        good = all_details(session, items).good_price
        item = compare.best(items, now) if data.asin is None else next((one for one in items if one.asin == data.asin), None)
        if item is None:
            raise AuthFailure(422, 'You don’t follow this product at that shop.')
        bought = TrackerPurchase(user_id=user_id, item_id=item.id, paid=paid, usual=good.usual, lowest=good.lowest,
            highest=good.highest, days=good.days, created_at=now, follow_until=now + timedelta(days=limits.FOLLOW_BOUGHT_DAYS)
            if followed < limits.PRODUCTS_PER_USER else None)
        session.add(bought)
        session.delete(watch)
        session.flush()
        return views(session, [(bought, item)])[0]


@router.get('/bought', response_model=list[Purchase])
def purchases(token: str = Depends(require_token), tracker: Service = Depends(service)):
    with tracker.scope() as session:
        return views(session, session.execute(select(TrackerPurchase, TrackerItem)
            .join(TrackerItem, TrackerItem.id == TrackerPurchase.item_id)
            .where(TrackerPurchase.user_id == tracker.user(session, token))
            .order_by(TrackerPurchase.created_at.desc(), TrackerPurchase.id)).all())


@router.patch('/bought/{purchase_id}', response_model=Purchase)
def correct(purchase_id: UUID, data: Paid, token: str = Depends(require_token), tracker: Service = Depends(service)):
    paid = amount(data.paid)
    with tracker.scope() as session:
        bought, item = mine(session, tracker.user(session, token), purchase_id)
        bought.paid, bought.told_price = paid, None
        session.flush()
        return views(session, [(bought, item)])[0]


@router.delete('/bought/{purchase_id}', status_code=204)
def forget(purchase_id: UUID, token: str = Depends(require_token), tracker: Service = Depends(service)):
    with tracker.scope() as session:
        session.delete(mine(session, tracker.user(session, token), purchase_id)[0])
    return Response(status_code=204)
