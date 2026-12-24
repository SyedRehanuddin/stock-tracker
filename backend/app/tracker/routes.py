"""Signed-in API for tracked products, price history and Telegram linking."""
from contextlib import contextmanager
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, func, select, text

from ..auth.dependencies import get_runtime, require_token
from ..auth.service import AuthFailure
from ..database.base import utc_now
from ..database.models import AccountStatus, User
from ..database.session import build_session_factory, session_scope
from ..live_prices import ProductError, expand_short_link, parse_target
from .. import mail
from . import insight, limits, shops, telegram
from .checker import KEEP_TRYING, SEND_ATTEMPTS, Checker, LimitReached, followed
from .models import TrackerAlert, TrackerDetail, TrackerEmail, TrackerFact, TrackerItem, TrackerPrice, TrackerShare, TrackerTelegram, TrackerWatch
from .providers import CheckFailed, http_client, load_keys

router = APIRouter(prefix='/api/tracker', tags=['tracker'])
HISTORY_LIMIT = 1500  # About a year at four checks a day.
ADD_LOCK = 8382745128
UPDATES_LIMIT = 100


class Body(BaseModel):
    model_config = ConfigDict(extra='forbid')


class WatchSettings(Body):
    pin: str | None = Field(default=None, pattern=r'^[1-9][0-9]{5}$')
    target: str | None = Field(default=None, max_length=20)


class Changes(WatchSettings):
    paused: bool = False


class NewProduct(WatchSettings):
    product: str = Field(min_length=1, max_length=2048)


class ProductView(BaseModel):
    id: UUID
    asin: str
    url: str
    name: str | None
    image_url: str | None
    price: Decimal | None
    list_price: Decimal | None
    available: bool | None
    rating: Decimal | None
    ratings_count: int | None
    checked_at: datetime | None
    failed_checks: int
    lowest: Decimal | None
    highest: Decimal | None
    pin: str | None
    target: Decimal | None
    paused: bool
    share: str | None  # The code in the address of its public page, while there is one.


class PricePoint(BaseModel):
    checked_at: datetime
    price: Decimal | None
    available: bool


class ProductList(BaseModel):
    items: list[ProductView]
    capacity: int
    telegram_linked: bool
    email_alerts: bool
    email_ready: bool  # Whether this site can send email at all.


class GoodPrice(BaseModel):
    """kind: early (too few days), lowest, low, usual, high, or none (no price now)."""
    kind: Literal['early', 'lowest', 'low', 'usual', 'high', 'none']
    days: int
    days_needed: int
    usual: Decimal | None
    lowest: Decimal | None
    highest: Decimal | None
    list_price_seen: bool | None
    target: Decimal | None = None  # A price worth waiting for, because it really had it on `target_days` days.
    target_days: int | None = None


class Rank(BaseModel):
    place: int
    name: str


class Option(BaseModel):
    asin: str
    name: str


class Topic(BaseModel):
    name: str
    liked: int
    disliked: int
    about: str | None = None


class Shop(BaseModel):
    name: str
    price: Decimal
    rating: float | None = None
    ratings: int | None = None


class VersionPrice(BaseModel):
    asin: str
    price: Decimal


class More(BaseModel):
    """From the fuller reply, which is read every few days, so it has its own date."""
    at: datetime
    topics: list[Topic] = []
    shops: list[Shop] = []
    versions: list[VersionPrice] = []
    returned: bool = False  # Amazon warns that buyers often send it back.


class Details(BaseModel):
    checked_at: datetime | None = None
    photos: list[str] = []
    features: list[str] = []
    specs: list[tuple[str, str]] = []
    stars: list[int] | None = None  # How many people gave 1, 2, 3, 4 and 5 stars.
    bought: int | None = None
    rank: Rank | None = None
    seller: str | None = None
    sellers: int | None = None
    delivery: list[str] = []
    options: list[Option] = []
    brand: str | None = None
    path: list[str] = []
    more: More | None = None
    good_price: GoodPrice


class Update(BaseModel):
    kind: Literal['price', 'sold-out', 'back', 'seller', 'alert']
    at: datetime
    product_id: UUID | None
    name: str | None
    before: Decimal | None = None
    after: Decimal | None = None
    seller_before: str | None = None
    seller: str | None = None
    text: str | None = None
    status: Literal['sent', 'waiting', 'not-sent'] | None = None
    by: list[Literal['telegram', 'email']] = []  # How a message was sent.


class Service:
    def __init__(self, auth, state):
        self.auth, self.state = auth, state

    def keys(self):
        return getattr(self.state, 'tracker_keys', None) or load_keys()

    def site(self):
        """The public address and private key that links in emails need."""
        return getattr(self.state, 'browser_settings', None)

    @contextmanager
    def client(self):
        shared = getattr(self.state, 'tracker_client', None)
        if shared is not None:
            yield shared
        else:
            with http_client() as client:
                yield client

    def scope(self):
        return session_scope(build_session_factory(self.auth.engine))

    def user(self, session, token, *, lock=False):
        return self.auth.authenticate_in_session(session, token, lock=lock).account.id


def service(request: Request, auth=Depends(get_runtime)):
    return Service(auth, request.app.state)


def target_price(value):
    try:
        return parse_target(value).quantize(Decimal('.01')) if value and value.strip() else None
    except ProductError as error:
        raise AuthFailure(422, str(error)) from None


def product_code(words):
    """The code of the first product in a link, a shared text, or a code typed on its own."""
    if code := shops.flipkart_code(words):
        return code
    if shops.FLIPKART_SHORT.search(words):
        raise AuthFailure(422, 'Flipkart\'s short links hide the product. Open the link, then copy the address from your browser.')
    try:
        short = None if shops.AMAZON.search(words) else shops.AMAZON_SHORT.search(words)
        found = shops.AMAZON.search(expand_short_link(short[0]) if short else words)
    except ProductError as error:
        raise AuthFailure(422, str(error)) from None
    code = found[1].upper() if found else words.strip()
    if not shops.CODE.fullmatch(code):
        code = code.upper()
    if not shops.CODE.fullmatch(code):
        raise AuthFailure(422, 'That isn’t an Amazon.in or Flipkart product link.')
    return code


def pin_allowed(code, pin):
    if pin is not None and shops.is_flipkart(code):
        raise AuthFailure(422, 'PIN codes work only for Amazon products.')


def owned(session, user_id, watch_id):
    row = session.execute(select(TrackerWatch, TrackerItem).join(TrackerItem, TrackerItem.id == TrackerWatch.item_id)
        .where(TrackerWatch.id == watch_id, TrackerWatch.user_id == user_id)).one_or_none()
    if row is None:
        raise AuthFailure(404, 'Product not found.')
    return row


def views(session, rows):
    ranges = {item_id: (low, high) for item_id, low, high in session.execute(
        select(TrackerPrice.item_id, func.min(TrackerPrice.price), func.max(TrackerPrice.price))
        .where(TrackerPrice.item_id.in_([item.id for _, item in rows])).group_by(TrackerPrice.item_id))}
    shared = dict(session.execute(select(TrackerShare.watch_id, TrackerShare.code)
                                  .where(TrackerShare.watch_id.in_([watch.id for watch, _ in rows]))).all())
    return [ProductView(id=watch.id, asin=item.asin, url=shops.url(item.asin), name=item.name,
        image_url=item.image_url, price=item.price, list_price=item.list_price, available=item.available,
        rating=item.rating, ratings_count=item.ratings_count, checked_at=item.checked_at, failed_checks=item.failures,
        lowest=ranges.get(item.id, (None, None))[0], highest=ranges.get(item.id, (None, None))[1],
        pin=watch.pin, target=watch.target_price, paused=watch.paused,
        share=shared.get(watch.id)) for watch, item in rows]


def price_points(session, item):
    rows = session.scalars(select(TrackerPrice).where(TrackerPrice.item_id == item.id)
                           .order_by(TrackerPrice.checked_at.desc()).limit(HISTORY_LIMIT)).all()
    return [PricePoint(checked_at=r.checked_at, price=r.price, available=r.available) for r in reversed(rows)]


def all_details(session, item):
    rows = session.execute(select(TrackerPrice.checked_at, TrackerPrice.price).where(
        TrackerPrice.item_id == item.id, TrackerPrice.checked_at > utc_now() - timedelta(days=insight.WINDOW_DAYS))
        .order_by(TrackerPrice.checked_at)).all()
    saved = session.get(TrackerDetail, item.id)
    return Details(**(saved.data | {'checked_at': saved.checked_at} if saved else {}), good_price=insight.good_price(
        rows, price=item.price, available=item.available, list_price=item.list_price))


@router.get('/products', response_model=ProductList)
def products(token: str = Depends(require_token), tracker: Service = Depends(service)):
    with tracker.scope() as session:
        user_id = tracker.user(session, token)
        rows = session.execute(select(TrackerWatch, TrackerItem).join(TrackerItem, TrackerItem.id == TrackerWatch.item_id)
            .where(TrackerWatch.user_id == user_id).order_by(TrackerWatch.created_at, TrackerWatch.id)).all()
        linked, emailed = session.get(TrackerTelegram, user_id), session.get(TrackerEmail, user_id)
        return ProductList(items=views(session, rows), capacity=limits.PRODUCTS_PER_USER,
                           telegram_linked=linked is not None and linked.chat_id is not None,
                           email_alerts=emailed is not None and emailed.since is not None,
                           email_ready=tracker.site() is not None and mail.ready(tracker.keys()))


@router.post('/products', response_model=ProductView, status_code=201)
def add(data: NewProduct, token: str = Depends(require_token), tracker: Service = Depends(service)):
    target = target_price(data.target)
    with tracker.scope() as session:  # Sign-in first: only members can make the server open a short link.
        tracker.user(session, token)
    asin = product_code(data.product)
    pin_allowed(asin, data.pin)
    with tracker.scope() as session:
        session.execute(text('SELECT pg_advisory_xact_lock(:key)'), {'key': ADD_LOCK})
        user_id = tracker.user(session, token, lock=True)
        mine = session.scalars(select(TrackerItem.asin).join(TrackerWatch, TrackerWatch.item_id == TrackerItem.id)
                               .where(TrackerWatch.user_id == user_id)).all()
        if shops.is_flipkart(asin) and '-' not in asin:  # No colour or size was named, so one that is followed already will do.
            same = select(TrackerItem.asin).where(TrackerItem.asin.like(asin + '-%')).order_by(TrackerItem.asin.in_(mine).desc(), TrackerItem.created_at)
            asin = session.scalar(same.limit(1)) or asin
        if asin in mine:
            raise AuthFailure(409, 'You’re already watching this product.')
        if len(mine) >= limits.PRODUCTS_PER_USER:
            raise AuthFailure(409, f'You can watch up to {limits.PRODUCTS_PER_USER} products. Remove one first.')
        item = session.scalar(select(TrackerItem).where(TrackerItem.asin == asin))
        # A closed account frees its places.
        others = session.scalar(select(func.count()).select_from(TrackerItem).where(followed(), TrackerItem.asin != asin))
        if others >= limits.PRODUCTS_IN_TOTAL:
            raise AuthFailure(409, 'The site is watching as many products as its free checks allow. Try again later.')
        if item is None:
            if not limits.take(session, f'new-products:{utc_now():%Y-%m-%d}', limits.NEW_PRODUCTS_PER_DAY_ALL):
                raise AuthFailure(429, 'The site has added as many new products as its free checks allow today. Try again tomorrow.')
            item = TrackerItem(asin=asin)
            session.add(item)
            session.flush()
        watch = TrackerWatch(user_id=user_id, item_id=item.id, pin=data.pin, target_price=target)
        session.add(watch)
        session.flush()
        return views(session, [(watch, item)])[0]


@router.patch('/products/{watch_id}', response_model=ProductView)
def change(watch_id: UUID, data: Changes, token: str = Depends(require_token), tracker: Service = Depends(service)):
    with tracker.scope() as session:
        watch, item = owned(session, tracker.user(session, token), watch_id)
        if 'target' in data.model_fields_set:
            watch.target_price = target_price(data.target)
        if 'pin' in data.model_fields_set:
            pin_allowed(item.asin, data.pin)
            watch.pin = data.pin
        if 'paused' in data.model_fields_set:
            watch.paused = data.paused
        watch.alerted_price = watch.pin_rejected_price = None
        session.flush()
        return views(session, [(watch, item)])[0]


@router.delete('/products/{watch_id}', status_code=204)
def remove(watch_id: UUID, token: str = Depends(require_token), tracker: Service = Depends(service)):
    with tracker.scope() as session:
        watch, _ = owned(session, tracker.user(session, token), watch_id)
        session.delete(watch)  # The product and its price history stay for others and for later.
    return Response(status_code=204)


@router.get('/products/{watch_id}/history', response_model=list[PricePoint])
def history(watch_id: UUID, token: str = Depends(require_token), tracker: Service = Depends(service)):
    with tracker.scope() as session:
        _, item = owned(session, tracker.user(session, token), watch_id)
        return price_points(session, item)


@router.get('/products/{watch_id}/details', response_model=Details)
def product_details(watch_id: UUID, token: str = Depends(require_token), tracker: Service = Depends(service)):
    with tracker.scope() as session:
        _, item = owned(session, tracker.user(session, token), watch_id)
        return all_details(session, item)


@router.get('/updates', response_model=list[Update])
def updates(token: str = Depends(require_token), tracker: Service = Depends(service)):
    """What changed on this person's products since they added them, newest first."""
    now = utc_now()
    start = now - timedelta(days=insight.WINDOW_DAYS)
    with tracker.scope() as session:
        user_id = tracker.user(session, token)
        watched = {item.id: (watch, item) for watch, item in session.execute(select(TrackerWatch, TrackerItem)
            .join(TrackerItem, TrackerItem.id == TrackerWatch.item_id).where(TrackerWatch.user_id == user_id))}
        prices, sellers = {}, {}
        for row in session.execute(select(TrackerPrice.item_id, TrackerPrice.checked_at, TrackerPrice.price,
                TrackerPrice.available).where(TrackerPrice.item_id.in_(watched), TrackerPrice.checked_at > start)
                .order_by(TrackerPrice.checked_at)):
            prices.setdefault(row[0], []).append(row[1:])
        for row in session.execute(select(TrackerFact.item_id, TrackerFact.checked_at, TrackerFact.seller)
                .where(TrackerFact.item_id.in_(watched), TrackerFact.checked_at > start).order_by(TrackerFact.checked_at)):
            sellers.setdefault(row[0], []).append(row[1:])
        found = []
        for item_id, (watch, item) in watched.items():
            for change in (*insight.price_changes(prices.get(item_id, ()), watch.created_at),
                           *insight.seller_changes(sellers.get(item_id, ()), watch.created_at)):
                found.append(Update(product_id=watch.id, name=item.name, **change))
        mine = {item.asin: (watch, item) for watch, item in watched.values()}
        for alert in session.scalars(select(TrackerAlert).where(TrackerAlert.user_id == user_id,
                TrackerAlert.created_at > start).order_by(TrackerAlert.created_at.desc()).limit(UPDATES_LIMIT)):
            watch, item = mine.get(insight.alert_product(alert.message), (None, None))
            reason, _, rest = alert.message.partition('\n')
            by = [way for way, at in (('telegram', alert.sent_at), ('email', alert.mailed_at)) if at]
            status = ('sent' if by else 'not-sent' if max(alert.attempts, alert.mail_attempts) >= SEND_ATTEMPTS
                      or alert.created_at < now - KEEP_TRYING else 'waiting')
            found.append(Update(kind='alert', at=alert.created_at, product_id=watch and watch.id,
                                name=item.name if item else rest.partition('\n')[0] or None, text=reason, status=status, by=by))
        return sorted(found, key=lambda update: update.at, reverse=True)[:UPDATES_LIMIT]


@router.post('/products/{watch_id}/check', response_model=ProductView)
def check_now(watch_id: UUID, token: str = Depends(require_token), tracker: Service = Depends(service)):
    with tracker.scope() as session:
        user_id = tracker.user(session, token)
        _, item = owned(session, user_id, watch_id)
        if not limits.take(session, f'check-now:{user_id}:{utc_now():%Y-%m-%d}', limits.CHECK_NOW_PER_DAY):
            raise AuthFailure(429, f'You can use "Check now" {limits.CHECK_NOW_PER_DAY} times a day.')
        if not limits.take(session, f'check-now:all:{utc_now():%Y-%m-%d}', limits.CHECK_NOW_PER_DAY_ALL):
            raise AuthFailure(429, 'Everyone together has used up today\'s "Check now". The next automatic check still comes.')
        item_id = item.id
    with tracker.client() as client:
        checker = Checker(tracker.auth.engine, client, tracker.keys(), site=tracker.site())
        try:
            checker.check(item_id, limit=limits.BRIGHTDATA_CHECK_NOW_UNTIL)
        except LimitReached as error:
            raise AuthFailure(503, f'{error}.') from None
        except CheckFailed:
            raise AuthFailure(502, 'The price couldn’t be read right now. Try again later.') from None
        checker.deliver()
        checker.deliver_mail()
    with tracker.scope() as session:
        return views(session, [owned(session, user_id, watch_id)])[0]


@router.post('/telegram/link')
def telegram_link(token: str = Depends(require_token), tracker: Service = Depends(service)):
    bot = tracker.keys().get('TELEGRAM_BOT_TOKEN')
    with tracker.scope() as session, tracker.client() as client:
        user_id = tracker.user(session, token)
        try:
            if bot is None:
                raise CheckFailed('No bot')
            return {'url': telegram.new_link(session, client, bot, user_id), 'minutes': telegram.CODE_MINUTES}
        except CheckFailed:
            raise AuthFailure(503, 'Telegram isn’t available right now. Try again later.') from None


@router.post('/telegram/confirm')
def telegram_confirm(token: str = Depends(require_token), tracker: Service = Depends(service)):
    """Called after the person pressed Start in Telegram."""
    bot = tracker.keys().get('TELEGRAM_BOT_TOKEN')
    with tracker.client() as client:
        with tracker.scope() as session:
            user_id = tracker.user(session, token)
            try:
                # With the bot on, Telegram brings the code to bot.py, and refuses to be asked for it here.
                ask = bot and tracker.keys().get('TELEGRAM_BOT') != 'on'
                offset = telegram.read_links(session, client, bot) if ask else None
            except CheckFailed:
                raise AuthFailure(503, 'Telegram isn’t available right now. Try again later.') from None
            session.flush()
            row = session.get(TrackerTelegram, user_id)
            linked = row is not None and row.chat_id is not None
        try:
            telegram.forget_updates(client, bot, offset)
        except CheckFailed:
            pass  # They are read again next time, which changes nothing.
    return {'linked': linked}


@router.delete('/telegram', status_code=204)
def telegram_unlink(token: str = Depends(require_token), tracker: Service = Depends(service)):
    with tracker.scope() as session:
        session.execute(delete(TrackerTelegram).where(TrackerTelegram.user_id == tracker.user(session, token)))
    return Response(status_code=204)
