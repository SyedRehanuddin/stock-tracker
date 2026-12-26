"""Check products that are due, decide who gets an alert, and deliver it.

No database transaction stays open while a price service is answering.
"""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, or_, select, text, update
from sqlalchemy.exc import IntegrityError

from .. import mail
from ..database.base import utc_now
from ..database.models import AccountStatus, User
from ..database.session import build_session_factory, session_scope
from . import cards, choices, compare, cutouts, details, emails, insight, limits, providers, shops, showcase, telegram
from .models import (
    TrackerAlert, TrackerChoices, TrackerDetail, TrackerEmail, TrackerFact, TrackerItem, TrackerPrice, TrackerPurchase, TrackerTelegram,
    TrackerWatch,
)
from .providers import CheckFailed, WrongLink

RUN_LOCK = 8382745127
SEND_ATTEMPTS = 5
AT_ONCE = 5
KEEP_TRYING = timedelta(hours=24)  # An older price alert is no longer useful.
LATE = timedelta(hours=1)
EARLY = timedelta(minutes=30)  # Scheduled runs never start at exactly the same minute.
NEVER = datetime(9999, 1, 1, tzinfo=UTC)  # The next check of a product whose link does not work. "Check now" still tries.


def reached():
    """Whether any message can get to a person. Needs outer joins to TrackerTelegram and TrackerEmail."""
    return or_(TrackerTelegram.chat_id.is_not(None), TrackerEmail.since.is_not(None))


def is_reached(session, user_id):
    return session.scalar(select(reached()).select_from(User).outerjoin(TrackerTelegram, TrackerTelegram.user_id == User.id)
                          .outerjoin(TrackerEmail, TrackerEmail.user_id == User.id).where(User.id == user_id))


def followed():
    """Products somebody with an open account watches or just bought, and the ones the demo shows. Places are few, so
    a product is only checked for a week for somebody no message can reach. It goes on once one can."""
    watched = select(TrackerWatch.id).join(User, User.id == TrackerWatch.user_id).outerjoin(
        TrackerTelegram, TrackerTelegram.user_id == User.id).outerjoin(TrackerEmail, TrackerEmail.user_id == User.id).where(
        or_(TrackerWatch.item_id == TrackerItem.id, TrackerWatch.other_id == TrackerItem.id), User.status == AccountStatus.ACTIVE,
        or_(reached(), TrackerWatch.created_at > utc_now() - timedelta(days=limits.UNREACHED_DAYS))).exists()
    bought = select(TrackerPurchase.id).join(User, User.id == TrackerPurchase.user_id).where(
        TrackerPurchase.item_id == TrackerItem.id, TrackerPurchase.follow_until > utc_now(), User.status == AccountStatus.ACTIVE).exists()
    return or_(watched, bought, TrackerItem.asin.in_(showcase.codes()))


class LimitReached(CheckFailed):
    """A free allowance is used up. Nothing was requested."""


class Answered(Exception):
    """The backup had a price while Bright Data was still busy."""
    def __init__(self, seen):
        self.seen = seen


ON_TARGET = 'At or below your target price'


@dataclass(frozen=True)
class Decision:
    reason: str | None       # Why to alert, or None
    alerted_price: object    # Value to remember on the watch


def decide(*, was_available, old_price, alerted_price, target, seen):
    """Pure rule: compare the last check with this one for a single watcher."""
    price = seen.price if seen.available else None
    if target is not None and price is not None and price <= target:
        if alerted_price is None or price < alerted_price or was_available is False:
            return Decision(ON_TARGET, price)
        return Decision(None, alerted_price)
    # Above the target again: the next time it is reached is news. Out of stock: keep what we knew.
    remembered = None if price is not None else alerted_price
    if seen.available and was_available is False:
        return Decision('Back in stock', remembered)
    if target is None and price is not None and old_price is not None and price < old_price:
        return Decision('Price dropped', remembered)
    return Decision(None, remembered)


def decide_between(*, was_available, old_price, here, there, alerted_price, target):
    """The same for a product at two shops. here: this shop's price now, there: the other's. None: it cannot be bought there.
    What counts is the best price of the two, and only a better one here is news."""
    before = compare.offer(old_price if was_available else None, there)
    known = was_available is not None or there is not None
    decision = decide(was_available=before.available if known else None, old_price=before.price, alerted_price=alerted_price,
                      target=target, seen=compare.offer(here, there))
    if decision.reason and (here is None or (there is not None and there < here)):
        return Decision(None, alerted_price)  # The other shop's own check tells about that one.
    return decision


@dataclass(frozen=True)
class Person:
    """Somebody to decide about, as they were when this check began."""
    watch_id: object
    user_id: object
    pin: str | None
    target: object
    rejected: object
    alerted: object
    decision: Decision
    there: object = None        # The other shop's price, if it can be bought there
    elsewhere: tuple = ()       # The line about the other shop
    rows: list | None = None    # The best prices of both until now


def rupees(value):
    return f'₹{value:,.2f}'


def alert_text(reason, asin, name, price, target, pin, confirmed, more=()):
    lines = [reason, name, f'Price: {rupees(price)}', *more]
    if target is not None:
        lines.append(f'Your target: {rupees(target)}')
    if pin is not None:
        lines.append(f'Confirmed for PIN {pin}' if confirmed else f'Not confirmed for PIN {pin}. Look at the price in the shop first.')
    return '\n'.join([*lines, shops.url(asin)])


class Checker:
    def __init__(self, engine, client, keys, *, site=None, out=lambda line: None):
        """site: BrowserSettings with the public address. Without it no alerts are emailed."""
        self.engine, self.client, self.keys, self.site, self.out = engine, client, keys, site, out
        self.mails = site is not None and mail.ready(keys)

    def _scope(self):
        return session_scope(build_session_factory(self.engine))

    def _take(self, *uses):
        """Count one use of every named allowance, or of none of them."""
        with self._scope() as session:
            if all(limits.take(session, name, limit) for name, limit in uses):
                return True
            session.rollback()
            return False

    def quick(self, asin, *, first=False, specs=False):
        """The price from Scrape.do or SerpApi, or None. Both answer in seconds, but have few free checks.
        "Sold out" does not count: it can mean only that place, or a page that did not load well.
        specs: only what the page says about a Flipkart product is wanted, so sold out is fine too."""
        month, today = providers.month(), f'{utc_now():%Y-%m-%d}'
        if shops.is_flipkart(asin):
            name, key, ask, everyone = 'serpapi', self.keys.get('SERPAPI_API_KEY'), providers.serpapi, limits.SERPAPI_PER_MONTH
            own = limits.SERPAPI_FIRST_PER_MONTH, limits.SERPAPI_BACKUP_PER_MONTH, limits.SERPAPI_BACKUP_PER_DAY
            if '-' not in asin:
                return None  # It needs the colour or size.
        else:
            name, key, ask, everyone = 'scrapedo', self.keys.get('SCRAPEDO_API_KEY'), providers.scrapedo, limits.SCRAPEDO_PER_MONTH
            own = limits.SCRAPEDO_FIRST_PER_MONTH, limits.SCRAPEDO_BACKUP_PER_MONTH, limits.SCRAPEDO_BACKUP_PER_DAY
        uses = [(f'{name}:first:{month}', own[0])] if first else [(f'{name}:backup:{month}', own[1]), (f'{name}:backup:{today}', own[2])]
        if specs:
            uses.append((f'{name}:specs:{asin}:{month}', limits.SPECS_ASKS_PER_MONTH))
        if key is None or not self._take((f'{name}:{month}', everyone), *uses):
            return None
        try:
            seen = ask(self.client, key, asin)
        except CheckFailed as error:
            self.out(f'{asin}: no {"first look" if first else "specifications" if specs else "backup price"}, {error}.')
            return None
        return seen if seen.available or specs else None

    def with_specs(self, item_id, asin, seen):
        """Bright Data mixes up Flipkart's specifications, and SerpApi has them in order. They hardly change, so it is
        asked only while a product has none: when its first look failed, or was before they were kept."""
        with self._scope() as session:
            saved = session.get(TrackerDetail, item_id)
            if saved is not None and saved.data.get('specs'):
                return seen
        more = self.quick(seen.code or asin, specs=True)
        found = {name: more.details[name] for name in ('about', 'specs') if name in more.details} if more else {}
        return replace(seen, details=found | seen.details)

    def read(self, asin, *, limit, fuller, waiting, first, last):
        """One reading, and whether it is Bright Data's. The order is at the top of providers.py.
        last: when this product last had a price."""
        if first and waiting and (seen := self.quick(asin, first=True)):
            return seen, False
        try:
            return self.fetch(asin, limit=limit, fuller=fuller, waiting=waiting), True
        except Answered as other:
            return other.seen, False
        except WrongLink:
            raise
        except CheckFailed as error:
            if waiting or last is None or last < utc_now() - timedelta(hours=limits.BACKUP_AFTER_HOURS):
                if seen := self.quick(asin):
                    self.out(f'{asin}: {error}. The backup has a price.')
                    return seen, False
            raise

    def fetch(self, asin, *, limit=limits.BRIGHTDATA_PER_MONTH, fuller=False, waiting=False):
        """From Bright Data."""
        key = self.keys.get('BRIGHTDATA_API_KEY')
        if key is None:
            raise LimitReached('Prices can’t be read right now. Try again later')
        left = providers.brightdata_credits_left(self.client, key)
        if left is not None and left <= limits.BRIGHTDATA_KEEP_FREE:
            raise LimitReached('The free price checks for this month are used up. They start again next month')
        today = f'{utc_now():%Y-%m-%d}'
        uses = (f'brightdata:{providers.month()}', limit), (f'brightdata:{today}', limits.BRIGHTDATA_PER_DAY)
        if fuller and self._take(*uses, (f'fuller:{today}', limits.FULLER_PER_DAY)):
            try:
                return providers.brightdata(self.client, key, asin, fuller=True)
            except CheckFailed as error:
                self.out(f'{asin}: fuller reply failed, {error}. Asking for the everyday one.')
        if not self._take(*uses):
            raise LimitReached('The free price checks for now are used up. The next automatic check tries again')
        if not waiting:
            return providers.brightdata(self.client, key, asin)

        def again():
            """Somebody waits, and this one is slow. The backup is quicker than a second request."""
            if seen := self.quick(asin):
                raise Answered(seen)
            return self._take(*uses, (f'second:{today}', limits.SECOND_ASKS_PER_DAY))
        return providers.brightdata(self.client, key, asin, again=again)

    def confirm(self, asin, pin, user_id, *, other=False):
        """Look again at one PIN code. The service whose free checks come back every month is first, then the two with
        one-time credit. Flipkart has only one service. None when nobody could answer.
        other: leave out the one that gives backup prices, because it would only agree with itself."""
        month = providers.month()
        if shops.is_flipkart(asin):
            services = (('SERPAPI_API_KEY', providers.serpapi, (f'serpapi:{month}', limits.SERPAPI_PER_MONTH),
                         (f'serpapi:user:{user_id}:{month}', limits.SERPAPI_PER_USER)),) if '-' in asin else ()  # It needs the colour or size.
        else:
            services = (
                ('SCRAPEDO_API_KEY', providers.scrapedo, (f'scrapedo:{month}', limits.SCRAPEDO_PER_MONTH),
                 (f'scrapedo:user:{user_id}:{month}', limits.SCRAPEDO_PER_USER)),
                ('CLAIR_API_KEY', providers.clair, ('clair:all', limits.CLAIR_IN_TOTAL), (f'clair:user:{user_id}', limits.CLAIR_PER_USER)),
                ('ASA_API_KEY', providers.asa, ('asa:all', limits.ASA_IN_TOTAL), (f'asa:user:{user_id}', limits.ASA_PER_USER)))
        for key_name, ask, everyone, own in services[other:]:
            key = self.keys.get(key_name)
            if key is None or not self._take(everyone, own):
                continue
            try:
                return ask(self.client, key, asin, pin)
            except CheckFailed as error:
                self.out(f'{asin}: PIN check failed, {error}.')
        return None

    def _reachable(self):
        """Needs outer joins to TrackerTelegram and TrackerEmail."""
        return or_(TrackerTelegram.chat_id.is_not(None), *([TrackerEmail.since.is_not(None)] if self.mails else []))

    def _tell_buyers(self, session, item, now):
        """Someone who bought this a few days ago may still be able to return it and pay less."""
        rows = session.scalars(select(TrackerPurchase).join(User, User.id == TrackerPurchase.user_id)
            .outerjoin(TrackerTelegram, TrackerTelegram.user_id == TrackerPurchase.user_id)
            .outerjoin(TrackerEmail, TrackerEmail.user_id == TrackerPurchase.user_id)
            .where(TrackerPurchase.item_id == item.id, TrackerPurchase.follow_until > now, User.status == AccountStatus.ACTIVE,
                   self._reachable()).with_for_update(of=TrackerPurchase)).all()
        for bought in rows:
            if item.price > (bought.told_price or bought.paid) * (1 - insight.CLOSE):
                continue  # A few rupees less are not worth a message.
            bought.told_price = item.price
            session.add(TrackerAlert(user_id=bought.user_id, message=alert_text('Cheaper than you paid', item.asin, item.name,
                item.price, None, None, False, [f'You paid: {rupees(bought.paid)}', 'If you can still return it, you could buy it again for less.'])))

    def _watchers(self, session, item_id):
        return session.scalars(select(TrackerWatch).join(User, User.id == TrackerWatch.user_id)
            .outerjoin(TrackerTelegram, TrackerTelegram.user_id == TrackerWatch.user_id)
            .outerjoin(TrackerEmail, TrackerEmail.user_id == TrackerWatch.user_id)
            .where(or_(TrackerWatch.item_id == item_id, TrackerWatch.other_id == item_id), User.status == AccountStatus.ACTIVE, TrackerWatch.paused.is_(False),
                   self._reachable())
            .order_by(TrackerWatch.created_at, TrackerWatch.id)).all()

    def _person(self, session, item, watch, seen):
        """Compare what was seen with what this person knew."""
        available, price = self._before(session, item, seen)
        old = {'was_available': available, 'old_price': price, 'alerted_price': watch.alerted_price, 'target': watch.target_price}
        known = watch.id, watch.user_id, watch.pin, watch.target_price, watch.rejected(item.asin), watch.alerted_price
        other = watch.other_id and session.get(TrackerItem, watch.item_id if watch.other_id == item.id else watch.other_id)
        if not other:
            return Person(*known, decide(**old, seen=seen))
        here, there = seen.price if seen.available else None, other.price if compare.on_sale(other) else None
        place, words = f'{cards.ELSEWHERE}{shops.shop(other.asin)}', None
        if there is not None and not compare.is_fresh(other, utc_now()):
            there, words = None, f'{place}: no new price since {cards.date(other.checked_at)}'
        # A price that does not count for this person's PIN code is no price for them.
        refused_here, refused_there = watch.rejected(item.asin), watch.rejected(other.asin)
        if there is not None and refused_there is not None and there >= refused_there:
            there, words = None, f'{place}: {rupees(there)}, but not for your PIN code'
        if here is not None and refused_here is not None and here >= refused_here:
            here = None
        words = words or (f'{place}: {rupees(there)}' if there is not None else f'{place}: sold out')
        return Person(*known, decide_between(**old, here=here, there=there), there, (words,),
            compare.together(*(session.execute(select(TrackerPrice.checked_at, TrackerPrice.price).where(TrackerPrice.item_id == one.id)
                .order_by(TrackerPrice.checked_at)).all() for one in (item, other))))

    @staticmethod
    def _before(session, item, seen):
        """What Bright Data said last. After a backup price that is not what the product shows now, and comparing two
        services with each other could make a change out of nothing. Its first price is a start and no change either."""
        saved = session.get(TrackerDetail, item.id)
        kept = saved and saved.data.get('before')
        if kept is None:
            return item.available, item.price
        return (seen.available, seen.price) if kept['available'] is None else (kept['available'], kept['price'] and Decimal(kept['price']))

    @staticmethod
    def _told_there(session, watch, item, person):
        """The other shop was checked at the same moment and is at least as cheap now, so its own message said it."""
        other = session.get(TrackerItem, watch.item_id if watch.other_id == item.id else watch.other_id)
        if not compare.on_sale(other) or other.price == person.there or other.price > item.price:
            return False
        refused = watch.rejected(other.asin)
        return compare.is_fresh(other, utc_now()) and (refused is None or other.price < refused)

    def check(self, item_id, *, limit=limits.BRIGHTDATA_PER_MONTH, scheduled=False):
        """Check one product for everyone watching it. Raises CheckFailed when there is no clear answer."""
        with self._scope() as session:
            item = session.get(TrackerItem, item_id)
            if item is None:
                raise CheckFailed('The product is no longer tracked')
            asin, last, first = item.asin, item.checked_at, item.checked_at is None
            amazon = not shops.is_flipkart(asin)  # Only Amazon has a fuller reply.
            fuller = amazon and scheduled and not first and self._fuller_due(session, item_id)
        try:
            seen, main = self.read(asin, limit=limit, fuller=fuller, waiting=not scheduled, first=first, last=last)
        except LimitReached:
            raise
        except CheckFailed as error:
            if not scheduled:  # A scheduled run says it itself.
                self.out(f'{asin}: FAILED while somebody waited, {error}.')
            with self._scope() as session:
                # One that had a price before may come back, so only a product that never had one is given up.
                session.execute(update(TrackerItem).where(TrackerItem.id == item_id).values(
                    failures=TrackerItem.failures + 1, next_check_at=NEVER if first and isinstance(error, WrongLink) else self._next(session)))
            raise
        if scheduled and main and not amazon:
            seen = self.with_specs(item_id, asin, seen)
        # Ask about PIN codes before saving, using the same people and prices the decision is based on.
        with self._scope() as session:
            item = session.get(TrackerItem, item_id)
            if item is None:
                raise CheckFailed('The product is no longer tracked')
            asin = self._pin_down(session, item, seen)
            before = item.checked_at
            # At the first look the person has the price in front of them. Bright Data's own check follows within the hour.
            people = [self._person(session, item, watch, seen) for watch in self._watchers(session, item_id)] if main or not first else []
            extras = self._extras(session, item_id, people, seen) if main else {}
        results, answers = [], {}
        for person in people:
            pin, target, rejected, two = person.pin, person.target, person.rejected, bool(person.elsewhere)
            more = ()
            price, confirmed, new_rejected = seen.price, False, None
            alert, remember = person.decision.reason, person.decision.alerted_price
            if not main:
                # Only a reached target is worth a message now, and only when a second service agrees. The rest waits for Bright Data.
                local, place = None, pin or providers.ANY_PIN
                if alert == ON_TARGET and not two and (rejected is None or seen.price < rejected):
                    if place not in answers:
                        answers[place] = self.confirm(asin, place, person.user_id, other=True)
                    local = answers[place]
                if local is None or not local.available or local.price > target:
                    results.append((person, None, person.alerted, rejected))
                else:
                    results.append((person, alert_text(alert, asin, seen.name, local.price, target, pin, pin is not None), remember, None))
                continue
            if two and rejected is not None and not (seen.available and seen.price < rejected):
                new_rejected = rejected  # Still true, whatever the other shop asks.
            if alert in (None, 'Price dropped') and person.user_id in extras:
                alert, more = extras[person.user_id].reason, extras[person.user_id].lines  # Says more than "Price dropped".
            elif alert == 'Price dropped' and pin is not None:
                pass  # Small drops are common, so they do not spend PIN credit.
            elif alert and pin is not None:
                kept = person.alerted if two and person.there is not None and target is not None and person.there <= target else None
                if rejected is not None and seen.price >= rejected:
                    alert, remember, new_rejected = None, kept, rejected
                else:
                    if pin not in answers:
                        answers[pin] = self.confirm(asin, pin, person.user_id)
                    local = answers[pin]
                    if local is not None:
                        cheaper_there = person.there is not None and local.available and person.there < local.price
                        if local.available and not cheaper_there and (target is None or local.price <= target or alert == 'Back in stock'):
                            price, confirmed = local.price, True
                        else:
                            alert, remember, new_rejected = None, kept, seen.price
            message = alert and alert_text(alert, asin, seen.name, price, target, pin, confirmed, (*person.elsewhere, *more))
            results.append((person, message, remember, new_rejected))
        with self._scope() as session:
            # People first, as everywhere: someone who is closing their account must not stop this check for the others.
            session.execute(select(User.id).where(User.id.in_(select(TrackerWatch.user_id).where(or_(TrackerWatch.item_id == item_id, TrackerWatch.other_id == item_id))
                .union(select(TrackerPurchase.user_id).where(TrackerPurchase.item_id == item_id)))).order_by(User.id)
                .with_for_update(read=True, key_share=True))
            item = session.scalar(select(TrackerItem).where(TrackerItem.id == item_id).with_for_update())
            if item is None:
                raise CheckFailed('The product is no longer tracked')
            if item.checked_at != before:
                return seen  # Another check finished first and already handled the alerts.
            now = utc_now()
            self._keep_before(session, item, now, main)
            item.name, item.available, item.checked_at = seen.name, seen.available, now
            # A new product is checked again in the next run, for what only the fuller reply or Bright Data has.
            item.next_check_at, item.failures = now if first and (amazon or not main) else self._next(session, now), 0
            if seen.available:  # Keep the last known price while out of stock.
                item.price, item.list_price = seen.price, seen.list_price
            item.image_url = seen.image_url or item.image_url
            item.rating = seen.rating if seen.rating is not None else item.rating
            item.ratings_count = seen.ratings_count if seen.ratings_count is not None else item.ratings_count
            session.add(TrackerPrice(item_id=item_id, checked_at=now, price=seen.price, available=seen.available))
            if seen.details and (main or first):
                self._keep_details(session, item_id, now, seen.details, main)
            for person, message, remember, new_rejected in results:
                watch = session.scalar(select(TrackerWatch).where(TrackerWatch.id == person.watch_id).with_for_update())
                if (watch is None or watch.target_price != person.target or watch.pin != person.pin
                        or item_id not in (watch.item_id, watch.other_id) or bool(watch.other_id) != bool(person.elsewhere)):
                    continue  # Removed or changed meanwhile: the next check decides again.
                if person.elsewhere and watch.alerted_price != person.alerted and watch.alerted_price is not None:
                    # The other shop was checked at the same moment and has told them already. Only a lower price is still news.
                    if remember is None or remember >= watch.alerted_price:
                        message, remember = None, watch.alerted_price
                if message and person.elsewhere and self._told_there(session, watch, item, person):
                    message = None
                watch.alerted_price = remember
                watch.reject(asin, new_rejected)
                if message:
                    session.add(TrackerAlert(user_id=watch.user_id, message=message))
            if seen.available and main:
                self._tell_buyers(session, item, now)
        return seen

    @staticmethod
    def _pin_down(session, item, seen):
        """A Flipkart address without a colour or size could show another one next time. The first one seen stays."""
        if seen.code and seen.code != item.asin and session.scalar(select(TrackerItem.id).where(TrackerItem.asin == seen.code)) is None:
            try:
                with session.begin_nested():
                    session.execute(update(TrackerItem).where(TrackerItem.id == item.id).values(asin=seen.code))
            except IntegrityError:
                return item.asin  # Someone added that one just now.
            return seen.code
        return item.asin

    @staticmethod
    def _extras(session, item_id, people, seen):
        """What people turned on themselves, as {user: Extra}. Reads only what earlier checks saved."""
        wanted = session.scalars(select(TrackerChoices).where(TrackerChoices.user_id.in_([person.user_id for person in people]),
            or_(TrackerChoices.lowest, TrackerChoices.big_drop, TrackerChoices.new_seller))).all() if seen.available else []
        if not wanted:
            return {}
        rows = session.execute(select(TrackerPrice.checked_at, TrackerPrice.price).where(TrackerPrice.item_id == item_id)
                               .order_by(TrackerPrice.checked_at)).all()
        sellers = session.scalars(select(TrackerFact.seller).where(TrackerFact.item_id == item_id,
            TrackerFact.seller.is_not(None)).order_by(TrackerFact.checked_at)).all()
        found = {}
        for w in wanted:
            person = next(person for person in people if person.user_id == w.user_id)
            best = person.there is None or seen.price <= person.there  # A low price is no news while the other shop asks less.
            found[w.user_id] = choices.extra(w, price=seen.price if best else None, seller=(seen.details or {}).get('seller'),
                                             rows=person.rows or rows, sellers=sellers, now=utc_now())
        return {user_id: extra for user_id, extra in found.items() if extra}

    @staticmethod
    def _fuller_due(session, item_id):
        saved = session.get(TrackerDetail, item_id)
        last = saved and saved.data.get('more')
        return not last or datetime.fromisoformat(last['at']) < utc_now() - timedelta(days=limits.FULLER_EVERY_DAYS)

    @staticmethod
    def _keep_before(session, item, now, main):
        """Before a backup price is saved, remember what Bright Data said last. See _before()."""
        saved = session.get(TrackerDetail, item.id)
        known = saved is not None and 'before' in saved.data
        if main and known:
            saved.data = {name: value for name, value in saved.data.items() if name != 'before'}
        elif not main and not known:
            before = {'before': {'available': item.available, 'price': None if item.price is None else str(item.price)}}
            if saved is None:
                session.add(TrackerDetail(item_id=item.id, data=before, checked_at=now))
                session.flush()
            else:
                saved.data = saved.data | before

    @staticmethod
    def _keep_details(session, item_id, now, found, main):
        if 'more' in found:
            found = found | {'more': found['more'] | {'at': now.isoformat()}}
        saved = session.get(TrackerDetail, item_id)
        if saved is None:
            session.add(TrackerDetail(item_id=item_id, data=found, checked_at=now))
        else:
            kept = {} if main else {'before': saved.data['before']}
            saved.data, saved.checked_at = details.merge(saved.data, found) | kept, now
        if not main:
            return  # What changes over time is only compared within one service.
        rank = found.get('rank', {})
        session.add(TrackerFact(item_id=item_id, checked_at=now, rank=rank.get('place'), rank_in=rank.get('name'),
                                seller=found.get('seller'), sellers=found.get('sellers'), bought=found.get('bought')))

    @staticmethod
    def _next(session, now=None):
        products = session.scalar(select(func.count()).select_from(TrackerItem).where(followed()))
        return (now or utc_now()) + timedelta(hours=limits.check_every(products)) - EARLY

    @staticmethod
    def _about(session, alert):
        """The product an alert is about, with its lowest price and newest seller. `watch` is None when this person
        bought it or removed it. With two shops the product keeps the name and photo of the first one."""
        item = session.scalar(select(TrackerItem).where(TrackerItem.asin == insight.alert_product(alert.message)))
        if item is None:
            return None, None, None, None
        watch = session.scalar(select(TrackerWatch).where(TrackerWatch.user_id == alert.user_id,
            or_(TrackerWatch.item_id == item.id, TrackerWatch.other_id == item.id)))
        detail = session.get(TrackerDetail, item.id)
        ids = [watch.item_id, watch.other_id] if watch is not None and watch.other_id else [item.id]
        lowest, highest = session.execute(select(func.min(TrackerPrice.price), func.max(TrackerPrice.price)).where(TrackerPrice.item_id.in_(ids))).one()
        lowest = None if lowest == highest else lowest  # A price that never moved is no low one.
        item = session.get(TrackerItem, ids[0]) or item
        return watch, item, lowest, detail and detail.data.get('seller')

    @staticmethod
    def _late(alert):
        """Said when a message waited, for quiet hours or a failed send, because the price can be another one by now."""
        waited = utc_now() - alert.created_at >= LATE and not alert.message.startswith(cards.WEEK + '\n')
        return f'This was the price on {cards.moment(alert.created_at)}.' if waited else None

    def summaries(self):
        """Write the weekly summaries that are due. The time is saved together with the message, so none comes twice."""
        now = utc_now()
        slot = choices.last_summary_time(now)
        due = (TrackerChoices.weekly_since < slot, User.status == AccountStatus.ACTIVE)
        people = select(TrackerChoices).join(User, User.id == TrackerChoices.user_id).where(*due)
        with self._scope() as session:
            for row in session.scalars(people.with_for_update(skip_locked=True, key_share=True, of=(TrackerChoices, User))).all():
                row.weekly_since = now
                message = choices.week_message(session, row.user_id, now) if now - slot < choices.SUMMARY_LATE else None
                if message:
                    session.add(TrackerAlert(user_id=row.user_id, message=message))

    def deliver(self):
        """Send waiting alerts. One is marked as sent only after Telegram accepted it, so none get lost."""
        token, sent, failed = self.keys.get('TELEGRAM_BOT_TOKEN'), 0, 0
        if token is None:
            return 0, 0
        with self._scope() as session:
            waiting = session.execute(select(TrackerAlert.id, TrackerAlert.message, TrackerTelegram.chat_id)
                .join(TrackerTelegram, TrackerTelegram.user_id == TrackerAlert.user_id)
                .join(User, User.id == TrackerAlert.user_id)
                .where(TrackerAlert.sent_at.is_(None), TrackerAlert.attempts < SEND_ATTEMPTS,
                       TrackerAlert.created_at > utc_now() - KEEP_TRYING,
                       TrackerTelegram.chat_id.is_not(None), User.status == AccountStatus.ACTIVE,
                       TrackerAlert.user_id.not_in(choices.quiet_people(session, utc_now())))
                .order_by(TrackerAlert.created_at)).all()
        buttons = self.keys.get('TELEGRAM_BOT') == 'on'  # Without the bot nobody would answer them.
        for alert_id, message, chat_id in waiting:
            with self._scope() as session:  # The row stays locked while sending, so two runs cannot both send it.
                alert = session.scalar(select(TrackerAlert).where(TrackerAlert.id == alert_id,
                    TrackerAlert.sent_at.is_(None)).with_for_update(skip_locked=True))
                if alert is None:
                    continue
                watch, item, lowest, seller = self._about(session, alert)
                if watch is not None and watch.paused:
                    continue
                alert.attempts += 1
                try:
                    if buttons:
                        telegram.show(self.client, token, chat_id, cards.alert(
                            message, watch, item, lowest, seller, late=self._late(alert), site=self.site and self.site.origin))
                    else:
                        late = self._late(alert)
                        telegram.send(self.client, token, chat_id, message + (f'\n{late}' if late else ''))
                    alert.sent_at = utc_now()
                    sent += 1
                except CheckFailed as error:
                    failed += 1
                    self.out(f'Alert not delivered: {error}.')
        return sent, failed

    def deliver_mail(self):
        """Email waiting alerts to people who asked for it. It never waits for Telegram, nor Telegram for it."""
        sent, failed = 0, 0
        if not self.mails:
            return 0, 0
        with self._scope() as session:
            quiet = choices.quiet_people(session, utc_now())
        wanted = (TrackerAlert.mailed_at.is_(None), TrackerAlert.mail_attempts < SEND_ATTEMPTS,
                  TrackerAlert.created_at > utc_now() - KEEP_TRYING, TrackerAlert.created_at >= TrackerEmail.since,
                  User.status == AccountStatus.ACTIVE,
                  TrackerAlert.user_id.not_in(quiet))
        rows = (select(TrackerAlert, User.email).join(User, User.id == TrackerAlert.user_id)
                .join(TrackerEmail, TrackerEmail.user_id == TrackerAlert.user_id).where(*wanted))
        with self._scope() as session:
            waiting = session.scalars(rows.with_only_columns(TrackerAlert.id).order_by(TrackerAlert.created_at)).all()
        for alert_id in waiting:
            with self._scope() as session:  # Locked while sending, as above. Asked again: they may have stopped emails.
                row = session.execute(rows.where(TrackerAlert.id == alert_id)
                                      .with_for_update(skip_locked=True, of=TrackerAlert)).one_or_none()
                if row is None:
                    continue
                alert, email = row
                watch, item, lowest, seller = self._about(session, alert)
                if watch is not None and watch.paused:
                    continue
                subject, content = emails.alert(alert.message, watch, item, lowest, seller, self.site,
                    emails.make_code(self.site.csrf_key, 'stop', alert.user_id, email), late=self._late(alert))
                try:
                    mail.post(self._scope, self.client, self.keys, email, subject, content, emails.uses(alert.user_id), self.site.origin)
                    alert.mailed_at = utc_now()
                    sent += 1
                except mail.NoneLeft:
                    failed += 1  # Not a failed try: it goes out if the next day starts before the alert is too old.
                    continue
                except CheckFailed as error:
                    failed += 1
                    self.out(f'Alert not emailed: {error}.')
                alert.mail_attempts += 1
        return sent, failed

    def run(self):
        """One scheduled run. Returns counts, or None when another run is still busy."""
        with self.engine.connect() as lock:
            if not lock.scalar(select(func.pg_try_advisory_lock(RUN_LOCK))):
                return None
            lock.commit()
            try:
                return self._run()
            finally:
                lock.execute(text('SELECT pg_advisory_unlock(:key)'), {'key': RUN_LOCK})
                lock.commit()

    def _run(self):
        with self._scope() as session:
            showcase.keep(session)
            limits.forget(session)
            due = session.execute(select(TrackerItem.id, TrackerItem.asin).where(
                TrackerItem.next_check_at <= utc_now(), followed()).order_by(TrackerItem.next_check_at)
                .limit(limits.PRODUCTS_IN_TOTAL)).all()
        # One answer can take over a minute, so a few products are checked at the same time.
        with ThreadPoolExecutor(AT_ONCE) as pool:
            checked = sum(pool.map(lambda row: self._try(*row), due))
        self.summaries()
        sent, unsent = self.deliver()
        mailed, unmailed = self.deliver_mail()
        cutouts.start(self._scope, self.client, self.keys, self.out)
        return {'due': len(due), 'checked': checked, 'failed': len(due) - checked,
                'alerts_sent': sent, 'alerts_waiting': unsent, 'emails_sent': mailed, 'emails_waiting': unmailed}

    def _try(self, item_id, asin):
        try:
            seen = self.check(item_id, scheduled=True)
        except CheckFailed as error:
            self.out(f'{asin}: FAILED, {error}.')
            return False
        self.out(f'{asin}: ' + (f'in stock, {rupees(seen.price)}.' if seen.available else 'out of stock.'))
        return True
