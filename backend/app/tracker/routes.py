"""Signed-in API for tracked products, price history and Telegram linking."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
import re
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, Request, Response
import httpx2
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, func, or_, select, text

from ..auth.dependencies import get_runtime, require_token
from ..auth.service import AuthFailure
from ..database.base import utc_now
from ..database.models import User
from ..database.session import build_session_factory, session_scope
from .. import mail
from . import audience, compare, cutouts, insight, limits, shops, telegram
from .checker import KEEP_TRYING, NEVER, SEND_ATTEMPTS, Checker, LimitReached, followed, is_reached
from .models import TrackerAlert, TrackerDetail, TrackerEmail, TrackerFact, TrackerItem, TrackerPrice, TrackerShare, TrackerTelegram, TrackerWatch
from .providers import CheckFailed, WrongLink, http_client, load_keys

router = APIRouter(prefix='/api/tracker', tags=['tracker'])
HISTORY_LIMIT = 1500  # About a year at four checks a day. For each shop.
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


class AtShop(BaseModel):
    """One of the two shops of a compared product."""
    asin: str
    url: str
    price: Decimal | None
    list_price: Decimal | None
    available: bool | None
    checked_at: datetime | None
    failed_checks: int
    fresh: bool  # An old price is shown, but never called the cheaper one.
    chosen: list[tuple[str, str]] = []  # The colour or size, when the shop names it


class ProductView(BaseModel):
    """With two shops, `asin`, `url`, the prices and the stock are those of the better one. Name and photo stay the same."""
    id: UUID
    asin: str
    url: str
    name: str | None
    image_url: str | None
    cutout: str | None = None  # The address of the same product without its background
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
    shops: list[AtShop] = []  # Both, the first one first. Empty while there is only one.
    stopped: bool = False  # Not checked by itself any more, because no message can reach this person.
    wrong_link: bool = False  # It never had a price and never will, so only "Check now" tries again.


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
    about: str | None = None  # Flipkart's text about the product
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
    chosen: list[tuple[str, str]] = []  # The colour or size of a Flipkart product, when it names it
    size_unknown: bool = False  # Clothes and shoes: Flipkart does not tell which size this is.
    source: str = ''  # The product code all of this is from. Only the good price is about both shops.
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
    shop: str | None = None  # Where it changed, for a product that is followed at two shops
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
    if not value or not value.strip():
        return None
    try:
        amount = Decimal(value.replace(',', '').replace('₹', '').strip())
    except InvalidOperation:
        raise AuthFailure(422, 'The target price must be a number, such as 4000.') from None
    if not amount.is_finite() or not 0 < amount < 10**9 or amount != round(amount, 2):
        raise AuthFailure(422, 'The target price must be more than zero, with at most two decimals.')
    return amount.quantize(Decimal('.01'))


def expand_short_link(link, client=None):
    """Turn an amzn.in share link into the amazon.in address it points to."""
    match = re.fullmatch(r'(?:https?://)?amzn\.in/((?:d/)?[A-Za-z0-9]{4,20})', link)
    if match is None:
        return link
    try:
        with client or httpx2.Client(trust_env=False, follow_redirects=False, timeout=10) as http:
            return http.get(f'https://amzn.in/{match[1]}').headers.get('location', '')
    except httpx2.HTTPError:
        raise AuthFailure(422, 'The short Amazon link could not be opened. Try the full link.') from None


def product_code(words):
    """The code of the first product in a link, a shared text, or a code typed on its own."""
    if code := shops.flipkart_code(words):
        return code
    if shops.FLIPKART_SHORT.search(words):
        raise AuthFailure(422, 'Flipkart’s short links hide the product. Open the link, then copy the address from your browser.')
    short = None if shops.AMAZON.search(words) else shops.AMAZON_SHORT.search(words)
    found = shops.AMAZON.search(expand_short_link(short[0]) if short else words)
    code = found[1].upper() if found else words.strip()
    if not shops.CODE.fullmatch(code):
        code = code.upper()
    if not shops.CODE.fullmatch(code):
        raise AuthFailure(422, 'That isn’t an Amazon or Flipkart product link. Open the product in the shop, then copy its address.')
    return code


def owned(session, user_id, watch_id):
    row = session.execute(select(TrackerWatch, TrackerItem).join(TrackerItem, TrackerItem.id == TrackerWatch.item_id)
        .where(TrackerWatch.id == watch_id, TrackerWatch.user_id == user_id)).one_or_none()
    if row is None:
        raise AuthFailure(404, 'This product is no longer on your list.')
    return row


def both(session, watch, item):
    """The product at its one or two shops, the first one first."""
    other = session.get(TrackerItem, watch.other_id) if watch.other_id else None
    return [item, other] if other else [item]


def at_shops(session, items):
    """Both shops for a page, or nothing when there is only one."""
    if len(items) < 2:
        return []
    now, saved = utc_now(), {item.id: session.get(TrackerDetail, item.id) for item in items}
    return [AtShop(asin=item.asin, url=shops.url(item.asin), price=item.price, list_price=item.list_price, available=item.available,
        checked_at=item.checked_at, failed_checks=item.failures, fresh=compare.is_fresh(item, now),
        chosen=saved[item.id].data.get('chosen', []) if saved[item.id] else []) for item in items]


def price_range(session, items):
    return session.execute(select(func.min(TrackerPrice.price), func.max(TrackerPrice.price))
                           .where(TrackerPrice.item_id.in_([item.id for item in items]))).one()


def views(session, rows):
    shared = dict(session.execute(select(TrackerShare.watch_id, TrackerShare.code)
                                  .where(TrackerShare.watch_id.in_([watch.id for watch, _ in rows]))).all())
    rows = [(watch, item, both(session, watch, item)) for watch, item in rows]
    checked = set(session.scalars(select(TrackerItem.id).where(TrackerItem.id.in_([i.id for *_, items in rows for i in items]), followed())))
    cut = cutouts.addresses(session, {i.id: i for *_, items in rows for i in items}.values())
    found = []
    for watch, item, items in rows:
        top, (low, high) = compare.best(items, utc_now()), price_range(session, items)
        rated = next((i for i in items if i.rating is not None), item)
        found.append(ProductView(id=watch.id, asin=top.asin, url=shops.url(top.asin), name=item.name or top.name,
            image_url=item.image_url or top.image_url, cutout=cut.get((item if item.image_url else top).id),
            price=top.price, list_price=top.list_price, available=top.available,
            rating=rated.rating, ratings_count=rated.ratings_count, checked_at=top.checked_at, failed_checks=top.failures,
            lowest=low, highest=high, pin=watch.pin, target=watch.target_price, paused=watch.paused,
            share=shared.get(watch.id), shops=at_shops(session, items), stopped=not checked.issuperset(i.id for i in items),
            wrong_link=top.next_check_at >= NEVER))
    return found


def saved_prices(session, item, since=None):
    """(time, price or None), oldest first."""
    rows = session.execute(select(TrackerPrice.checked_at, TrackerPrice.price).where(TrackerPrice.item_id == item.id,
        *([TrackerPrice.checked_at > since] if since else [])).order_by(TrackerPrice.checked_at.desc()).limit(HISTORY_LIMIT)).all()
    return [tuple(row) for row in reversed(rows)]


def best_prices(session, items, since=None):
    rows = [saved_prices(session, item, since) for item in items]
    return compare.together(*rows) if len(rows) > 1 else rows[0]


def as_points(rows):
    return [PricePoint(checked_at=at, price=price, available=price is not None) for at, price in rows]


def price_points(session, items):
    """With two shops, the best price at each moment."""
    return as_points(best_prices(session, items))


def all_details(session, items):
    since = utc_now() - timedelta(days=insight.WINDOW_DAYS)
    top = compare.best(items, utc_now())
    reached = price_range(session, [top])[1] if len(items) > 1 else None
    source = next((item for item in items if not shops.is_flipkart(item.asin)), items[0])  # Amazon's page tells more.
    saved = session.get(TrackerDetail, source.id)
    data = saved.data | {'checked_at': saved.checked_at} if saved else {}
    clothes = shops.is_flipkart(source.asin) and re.search('clothing|footwear', next(iter(data.get('path', ())), ''), re.I)
    return Details(**data, source=source.asin, size_unknown=bool(clothes) and 'Size' not in dict(data.get('chosen', ())),
        good_price=insight.good_price(best_prices(session, items, since), price=top.price, available=top.available,
                                      list_price=top.list_price, reached=reached))


@router.get('/products', response_model=ProductList)
def products(token: str = Depends(require_token), tracker: Service = Depends(service)):
    with tracker.scope() as session:
        user_id = tracker.user(session, token)
        rows = session.execute(select(TrackerWatch, TrackerItem).join(TrackerItem, TrackerItem.id == TrackerWatch.item_id)
            .where(TrackerWatch.user_id == user_id).order_by(TrackerWatch.created_at, TrackerWatch.id)).all()
        audience.was_here(session, user_id)
        linked, emailed = session.get(TrackerTelegram, user_id), session.get(TrackerEmail, user_id)
        return ProductList(items=views(session, rows), capacity=limits.PRODUCTS_PER_USER,
                           telegram_linked=linked is not None and linked.chat_id is not None,
                           email_alerts=emailed is not None and emailed.since is not None,
                           email_ready=tracker.site() is not None and mail.ready(tracker.keys()))


def my_codes(session, user_id):
    """Every product code this person follows, at either shop."""
    return session.scalars(select(TrackerItem.asin).join(TrackerWatch, or_(TrackerWatch.item_id == TrackerItem.id,
        TrackerWatch.other_id == TrackerItem.id)).where(TrackerWatch.user_id == user_id)).all()


def named(session, asin, mine):
    """A Flipkart link that named no colour or size means one that is followed already, if there is one."""
    if not shops.is_flipkart(asin) or '-' in asin:
        return asin
    same = select(TrackerItem.asin).where(TrackerItem.asin.like(asin + '-%')).order_by(TrackerItem.asin.in_(mine).desc(), TrackerItem.created_at)
    return session.scalar(same.limit(1)) or asin


def room_for(session, asin):
    # A closed account frees its places.
    others = session.scalar(select(func.count()).select_from(TrackerItem).where(followed(), TrackerItem.asin != asin))
    if others >= limits.PRODUCTS_IN_TOTAL:
        raise AuthFailure(409, 'The site is watching as many products as its free checks allow. Try again later.')


def new_item(session, asin, user_id):
    """When one of these limits is reached, nothing is counted: the caller's transaction ends here."""
    today = f'{utc_now():%Y-%m-%d}'
    # Counted by address, so that deleting the account and making it again does not start at 0.
    if not limits.take(session, f'new-products:{limits.address(session.get(User, user_id).email)}:{today}', limits.NEW_PRODUCTS_PER_DAY):
        raise AuthFailure(429, f'You can add {limits.NEW_PRODUCTS_PER_DAY} products a day that nobody else watches yet, and today’s are used up. Try again tomorrow.')
    if not is_reached(session, user_id) and not limits.take(session, f'new-products:unreached:{today}', limits.NEW_PRODUCTS_UNREACHED):
        raise AuthFailure(429, 'Many people added new products today. Connect Telegram or turn on email in Settings to add yours now, or try again tomorrow.')
    if not limits.take(session, f'new-products:{today}', limits.NEW_PRODUCTS_PER_DAY_ALL):
        raise AuthFailure(429, 'The site has added as many new products as its free checks allow today. Try again tomorrow.')
    item = TrackerItem(asin=asin)
    session.add(item)
    session.flush()
    return item


def cut_out(tracker):
    """For a product that was known already. A new one gets a price check first, which starts this too."""
    with tracker.client() as client:
        cutouts.start(tracker.scope, client, tracker.keys())


@router.post('/products', response_model=ProductView, status_code=201)
def add_one(data: NewProduct, later: BackgroundTasks, token: str = Depends(require_token), tracker: Service = Depends(service)):
    added = add(data, token, tracker)
    if added.checked_at is not None:
        later.add_task(cut_out, tracker)
    return added


def add(data, token, tracker):
    target = target_price(data.target)
    with tracker.scope() as session:  # Sign-in first: only members can make the server open a short link.
        tracker.user(session, token)
    asin = product_code(data.product)
    with tracker.scope() as session:
        session.execute(text('SELECT pg_advisory_xact_lock(:key)'), {'key': ADD_LOCK})
        user_id = tracker.user(session, token, lock=True)
        mine = my_codes(session, user_id)
        asin = named(session, asin, mine)
        if asin in mine:
            raise AuthFailure(409, 'You’re already watching this product.')
        if session.scalar(select(func.count()).select_from(TrackerWatch).where(TrackerWatch.user_id == user_id)) >= limits.PRODUCTS_PER_USER:
            raise AuthFailure(409, f'You can watch up to {limits.PRODUCTS_PER_USER} products. Remove one first.')
        room_for(session, asin)
        item = session.scalar(select(TrackerItem).where(TrackerItem.asin == asin)) or new_item(session, asin, user_id)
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
            watch.pin = data.pin
        if 'paused' in data.model_fields_set:
            watch.paused = data.paused
        watch.forget_alerts()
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
        return price_points(session, both(session, *owned(session, tracker.user(session, token), watch_id)))


@router.get('/products/{watch_id}/details', response_model=Details)
def product_details(watch_id: UUID, token: str = Depends(require_token), tracker: Service = Depends(service)):
    with tracker.scope() as session:
        return all_details(session, both(session, *owned(session, tracker.user(session, token), watch_id)))


@router.get('/updates', response_model=list[Update])
def updates(token: str = Depends(require_token), tracker: Service = Depends(service)):
    """What changed on this person's products since they added them, newest first."""
    now = utc_now()
    start = now - timedelta(days=insight.WINDOW_DAYS)
    with tracker.scope() as session:
        user_id = tracker.user(session, token)
        watched, mine = {}, {}
        for watch, item in session.execute(select(TrackerWatch, TrackerItem)
                .join(TrackerItem, TrackerItem.id == TrackerWatch.item_id).where(TrackerWatch.user_id == user_id)).all():
            for found in both(session, watch, item):
                watched[found.id] = watch, item, shops.shop(found.asin) if watch.other_id else None
                mine[found.asin] = watch, item, watched[found.id][2]
        prices, sellers = {}, {}
        for row in session.execute(select(TrackerPrice.item_id, TrackerPrice.checked_at, TrackerPrice.price,
                TrackerPrice.available).where(TrackerPrice.item_id.in_(watched), TrackerPrice.checked_at > start)
                .order_by(TrackerPrice.checked_at)):
            prices.setdefault(row[0], []).append(row[1:])
        for row in session.execute(select(TrackerFact.item_id, TrackerFact.checked_at, TrackerFact.seller)
                .where(TrackerFact.item_id.in_(watched), TrackerFact.checked_at > start).order_by(TrackerFact.checked_at)):
            sellers.setdefault(row[0], []).append(row[1:])
        found = []
        for item_id, (watch, item, shop) in watched.items():
            for change in (*insight.price_changes(prices.get(item_id, ()), watch.created_at),
                           *insight.seller_changes(sellers.get(item_id, ()), watch.created_at)):
                found.append(Update(product_id=watch.id, name=item.name, shop=shop, **change))
        for alert in session.scalars(select(TrackerAlert).where(TrackerAlert.user_id == user_id,
                TrackerAlert.created_at > start).order_by(TrackerAlert.created_at.desc()).limit(UPDATES_LIMIT)):
            watch, item, shop = mine.get(insight.alert_product(alert.message), (None, None, None))
            reason, _, rest = alert.message.partition('\n')
            by = [way for way, at in (('telegram', alert.sent_at), ('email', alert.mailed_at)) if at]
            status = ('sent' if by else 'not-sent' if max(alert.attempts, alert.mail_attempts) >= SEND_ATTEMPTS
                      or alert.created_at < now - KEEP_TRYING else 'waiting')
            found.append(Update(kind='alert', at=alert.created_at, product_id=watch and watch.id,
                                name=item.name if item else rest.partition('\n')[0] or None, text=reason, shop=shop,
                                status=status, by=by))
        return sorted(found, key=lambda update: update.at, reverse=True)[:UPDATES_LIMIT]


def log(line):
    print(line, flush=True)


def look(checker, item_id):
    """Read a price for a person who is waiting. Returns what to tell them when it did not work."""
    try:
        checker.check(item_id, limit=limits.BRIGHTDATA_CHECK_NOW_UNTIL)
    except LimitReached as error:
        return AuthFailure(503, f'{error}.')
    except WrongLink as error:
        return AuthFailure(422, f'{error}.')
    except CheckFailed:
        return AuthFailure(502, 'The price couldn’t be read. Try again in a few minutes, or wait for the next automatic check.')
    return None


@router.post('/products/{watch_id}/check', response_model=ProductView)
def check_now(watch_id: UUID, token: str = Depends(require_token), tracker: Service = Depends(service)):
    with tracker.scope() as session:
        user_id = tracker.user(session, token)
        items = both(session, *owned(session, user_id, watch_id))
        ids = [item.id for item in items]
        # The first price of a new product comes by itself, so it is not one of the person's own checks. Once for each product.
        first = all(item.checked_at is None and not item.failures for item in items) and limits.take(session, f'first-price:{watch_id}:{utc_now():%Y-%m-%d}', 1)
        if not first and not limits.take(session, f'check-now:{user_id}:{utc_now():%Y-%m-%d}', limits.CHECK_NOW_PER_DAY):
            raise AuthFailure(429, f'You can use "Check now" {limits.CHECK_NOW_PER_DAY} times a day, and today’s are used up. The automatic checks go on.')
        if not all([limits.take(session, f'check-now:all:{utc_now():%Y-%m-%d}', limits.CHECK_NOW_PER_DAY_ALL) for _ in ids]):
            raise AuthFailure(429, 'Everyone together has used up today\'s "Check now". The next automatic check still comes.')
    with tracker.client() as client:
        checker = Checker(tracker.auth.engine, client, tracker.keys(), site=tracker.site(), out=log)
        with ThreadPoolExecutor(len(ids)) as pool:  # One answer can take a minute, so two shops are asked at once.
            failed = [error for error in pool.map(lambda id: look(checker, id), ids) if error]
        if len(failed) == len(ids):  # With two shops, one new price is worth showing.
            raise failed[0]
        checker.deliver()
        checker.deliver_mail()
        cutouts.start(tracker.scope, client, tracker.keys())
    with tracker.scope() as session:
        return views(session, [owned(session, user_id, watch_id)])[0]


@router.post('/telegram/link')
def telegram_link(token: str = Depends(require_token), tracker: Service = Depends(service)):
    bot = tracker.keys().get('TELEGRAM_BOT_TOKEN')
    with tracker.scope() as session:
        tracker.user(session, token)
    try:
        if bot is None:
            raise CheckFailed('No bot')
        with tracker.client() as client:
            name = telegram.username(client, bot)
    except CheckFailed:
        raise AuthFailure(503, 'Telegram isn’t available right now. Try again later.') from None
    with tracker.scope() as session:  # Asked again, with the lock a new password needs: a session it ended connects nothing.
        return {'url': telegram.new_link(session, name, tracker.user(session, token, lock=True)), 'minutes': telegram.CODE_MINUTES}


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
