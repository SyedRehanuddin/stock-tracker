"""A public page for one product, made and stopped by the person who watches it.

Whoever has the link sees what Amazon shows everyone plus our saved prices. Nothing about the person is read
here, and nothing here asks a price service.
"""
from datetime import datetime
from decimal import Decimal
from html import escape
import re
import secrets
import string
from uuid import UUID

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert

from ..auth.dependencies import require_token
from ..auth.service import AuthFailure
from ..database.base import utc_now
from ..database.models import AccountStatus, User
from ..database.session import build_session_factory, session_scope
from . import cards, compare, cutouts, poster, shops, showcase
from .models import TrackerItem, TrackerShare, TrackerWatch
from .compare_routes import Line, lines
from .routes import (
    AtShop, Details, PricePoint, ProductView, Service, all_details, at_shops, both, owned, price_points, price_range, service, views,
)

router = APIRouter(prefix='/api/tracker', tags=['public pages'])
# Letters and digits only: chat apps leave a `-` or `_` at the end out of the link. 22 of them cannot be guessed.
LETTERS, LENGTH = string.ascii_letters + string.digits, 22
CODE = re.compile(f'[A-Za-z0-9]{{{LENGTH}}}')


class SharedProduct(BaseModel):
    """Not ProductView: a field added there for its owner must never appear here by itself."""
    asin: str
    name: str | None
    image_url: str | None
    cutout: str | None = None
    price: Decimal | None
    list_price: Decimal | None
    available: bool | None
    rating: Decimal | None
    ratings_count: int | None
    checked_at: datetime | None
    lowest: Decimal | None
    highest: Decimal | None
    shops: list[AtShop] = []


class Shared(BaseModel):
    product: SharedProduct
    points: list[PricePoint]
    details: Details
    lines: list[Line] = []  # Each shop by itself, when there are two


def find(session, code):
    """The product behind a link, at its one or two shops, or None. A closed account's links stop too."""
    row = session.execute(select(TrackerWatch, TrackerItem).join(TrackerWatch, TrackerWatch.item_id == TrackerItem.id)
        .join(TrackerShare, TrackerShare.watch_id == TrackerWatch.id).join(User, User.id == TrackerWatch.user_id)
        .where(TrackerShare.code == code, User.status == AccountStatus.ACTIVE)).one_or_none() if CODE.fullmatch(code) else None
    return row and both(session, *row)


def read(session, items):
    points, details = price_points(session, items), all_details(session, items)
    item, top = items[0], compare.best(items, utc_now())
    details.delivery, details.options = [], []  # Delivery depends on the place, and other versions are for members.
    if details.more:
        details.more.versions = []
    low, high = price_range(session, items)
    return Shared(points=points, details=details, lines=lines(session, items) if len(items) > 1 else [], product=SharedProduct(asin=top.asin,
        name=item.name, image_url=item.image_url, cutout=cutouts.addresses(session, [item]).get(item.id), price=top.price, list_price=top.list_price, available=top.available,
        rating=item.rating, ratings_count=item.ratings_count, checked_at=top.checked_at, lowest=low, highest=high, shops=at_shops(session, items)))


@router.get('/shared/{code}', response_model=Shared)
def shared(code: str, tracker: Service = Depends(service)):
    with tracker.scope() as session:
        items = find(session, code)
        if items is None:
            raise AuthFailure(404, 'This link no longer works.')
        return read(session, items)


@router.get('/demo', response_model=list[Shared])
def demo(tracker: Service = Depends(service)):
    """What the site itself saved for the demo products, for anyone. Empty until the first check."""
    return showcase.answer(tracker.state, lambda: _demo(tracker))


def _demo(tracker):
    with tracker.scope() as session:
        items = {item.asin: item for item in session.scalars(select(TrackerItem).where(
            TrackerItem.asin.in_(showcase.codes()), TrackerItem.checked_at.is_not(None)))}
        return [read(session, [items[code] for code in (asin, showcase.ALSO_AT.get(asin)) if code in items])
                for asin in showcase.PRODUCTS if asin in items]


@router.post('/products/{watch_id}/share', response_model=ProductView)
def start(watch_id: UUID, token: str = Depends(require_token), tracker: Service = Depends(service)):
    """Asking again gives the same link."""
    with tracker.scope() as session:
        row = owned(session, tracker.user(session, token), watch_id)
        session.execute(insert(TrackerShare).values(watch_id=watch_id, code=''.join(secrets.choice(LETTERS) for _ in range(LENGTH)))
                        .on_conflict_do_nothing(index_elements=[TrackerShare.watch_id]))
        return views(session, [row])[0]


@router.delete('/products/{watch_id}/share', response_model=ProductView)
def stop(watch_id: UUID, token: str = Depends(require_token), tracker: Service = Depends(service)):
    with tracker.scope() as session:
        row = owned(session, tracker.user(session, token), watch_id)
        session.execute(delete(TrackerShare).where(TrackerShare.watch_id == watch_id))
        return views(session, [row])[0]


def verdict(product, good):
    """Its colour and one sentence. The page says the same (frontend/src/site/SharedPage.tsx)."""
    if product.checked_at is None or not product.available or product.price is None:
        return 'none', 'There is no price right now.' if product.checked_at else 'The first price is on its way.'
    return {
        'lowest': ('buy', f'The lowest price in {good.days} days.'), 'low': ('buy', 'Less than it usually costs.'),
        'usual': ('wait', 'About what it usually costs.'), 'high': ('wait', 'More than it usually costs.'),
    }.get(good.kind, ('none', 'Too early to say if that is a good price.'))


def headline(product):
    """What the picture says in the largest letters."""
    if product.checked_at is None:
        return 'No price yet'
    return cards.inr(product.price) if product.available and product.price is not None else 'Sold out'


def place(code):
    return 'Flipkart' if shops.is_flipkart(code) else 'Amazon.in'


def tags(found, address):
    """What LinkedIn, WhatsApp and others read. They keep a copy for days, so the price carries its date."""
    product, day = found.product, found.product.checked_at and poster.day(found.product.checked_at)
    name = cards.short_name(product.name, product.asin)
    title = f'{name}: {headline(product)}' + (cards.at_shop(product) if product.available else '') + (f' on {day}' if day else '')
    words = verdict(product, found.details.good_price)[1]
    if product.lowest is not None and product.lowest != product.highest:
        words += f' Between {cards.inr(product.lowest)} and {cards.inr(product.highest)} so far.'
    words += f' See the price history on {" and ".join(place(one.asin) for one in product.shops) or place(product.asin)}' + (', checked two to four times a day.' if compare.is_fresh(product, utc_now()) else '.')
    return preview(title, words, address, f'{address}.png?v={int(product.checked_at.timestamp()) if product.checked_at else 0}')


def preview(title, words, address, picture):
    pairs = [('name', 'description', words), ('name', 'robots', 'noindex'), ('property', 'og:type', 'website'),
             ('property', 'og:site_name', 'BuyYet'), ('property', 'og:title', title), ('property', 'og:description', words),
             ('property', 'og:url', address), ('property', 'og:image', picture), ('property', 'og:image:type', 'image/png'),
             ('property', 'og:image:width', str(poster.WIDTH)), ('property', 'og:image:height', str(poster.HEIGHT)),
             ('property', 'og:image:alt', f'{title}. {words}'), ('name', 'twitter:card', 'summary_large_image')]
    return f'<title>{escape(title)} | BuyYet</title>' + ''.join(
        f'<meta {kind}="{key}" content="{escape(value)}">' for kind, key, value in pairs)


def pages(index, engine, origin):
    """The page and its preview picture. The page is the usual one with its title and preview filled in."""
    routes = APIRouter()
    plain = re.sub(r'<title>.*?</title>|<meta name="description"[^>]*>', '', index, flags=re.S)

    def look(code):
        with session_scope(build_session_factory(engine())) as session:
            items = find(session, code)
            return items and read(session, items)

    def picture(code: str):
        found = look(code)
        if found is None:
            return Response(poster.gone(), media_type='image/png')
        return Response(poster.draw(cards.short_name(found.product.name, found.product.asin), headline(found.product),
            *verdict(found.product, found.details.good_price), found.product.checked_at,
            tuple((point.checked_at, point.price) for point in found.points), place(found.product.asin),
            bool(found.product.available and found.product.price is not None)), media_type='image/png')

    def page(code: str):
        status, head = 200, ''
        try:
            found = look(code) if CODE.fullmatch(code) else None
            if found is None:
                # Chat apps only show a preview for a page that answers normally, so this one does too. The price itself stays a 404.
                head = preview('Link not working', 'Its owner stopped sharing it, or a part of the address is missing.', origin, f'{origin}/p/gone.png')
            else:
                head = tags(found, f'{origin}/p/{code}')
        except Exception as error:  # The page still opens and says that the server had a problem.
            print(f'A public page could not be read ({type(error).__name__}).', flush=True)
            status, head = 503, '<title>BuyYet</title>'
        return Response(plain.replace('</head>', head + '</head>', 1), status, media_type='text/html')

    routes.add_api_route('/p/{code}.png', picture, methods=['GET', 'HEAD'], include_in_schema=False)
    routes.add_api_route('/p/{code}', page, methods=['GET', 'HEAD'], include_in_schema=False)
    return routes
