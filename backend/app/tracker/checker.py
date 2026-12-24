"""Check products that are due, decide who gets an alert, and deliver it.

No database transaction stays open while a price service is answering.
"""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import func, or_, select, text, update
from sqlalchemy.exc import IntegrityError

from .. import mail
from ..database.base import utc_now
from ..database.models import AccountStatus, User
from ..database.session import build_session_factory, session_scope
from . import cards, choices, details, emails, insight, limits, providers, shops, showcase, telegram
from .models import (
    TrackerAlert, TrackerChoices, TrackerDetail, TrackerEmail, TrackerFact, TrackerItem, TrackerPrice, TrackerPurchase, TrackerTelegram,
    TrackerWatch,
)
from .providers import CheckFailed

RUN_LOCK = 8382745127
SEND_ATTEMPTS = 5
AT_ONCE = 5
KEEP_TRYING = timedelta(hours=24)  # An older price alert is no longer useful.
LATE = timedelta(hours=1)
EARLY = timedelta(minutes=30)  # Scheduled runs never start at exactly the same minute.


def followed():
    """Products somebody with an open account watches or just bought, and the ones the demo shows."""
    watched = select(TrackerWatch.id).join(User, User.id == TrackerWatch.user_id).where(
        TrackerWatch.item_id == TrackerItem.id, User.status == AccountStatus.ACTIVE).exists()
    bought = select(TrackerPurchase.id).join(User, User.id == TrackerPurchase.user_id).where(
        TrackerPurchase.item_id == TrackerItem.id, TrackerPurchase.follow_until > utc_now(), User.status == AccountStatus.ACTIVE).exists()
    return or_(watched, bought, TrackerItem.asin.in_(showcase.PRODUCTS))


class LimitReached(CheckFailed):
    """A free allowance is used up. Nothing was requested."""


@dataclass(frozen=True)
class Decision:
    reason: str | None       # Why to alert, or None
    alerted_price: object    # Value to remember on the watch


def decide(*, was_available, old_price, alerted_price, target, seen):
    """Pure rule: compare the last check with this one for a single watcher."""
    price = seen.price if seen.available else None
    if target is not None and price is not None and price <= target:
        if alerted_price is None or price < alerted_price or was_available is False:
            return Decision('At or below your target price', price)
        return Decision(None, alerted_price)
    # Above the target again: the next time it is reached is news. Out of stock: keep what we knew.
    remembered = None if price is not None else alerted_price
    if seen.available and was_available is False:
        return Decision('Back in stock', remembered)
    if target is None and price is not None and old_price is not None and price < old_price:
        return Decision('Price dropped', remembered)
    return Decision(None, remembered)


def rupees(value):
    return f'₹{value:,.2f}'


def alert_text(reason, asin, name, price, target, pin, confirmed, more=()):
    lines = [reason, name, f'Price: {rupees(price)}', *more]
    if target is not None:
        lines.append(f'Your target: {rupees(target)}')
    if pin is not None:
        lines.append(f'Confirmed for PIN {pin}' if confirmed else f'Price not confirmed for your PIN ({pin})')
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

    def fetch(self, asin, *, limit=limits.BRIGHTDATA_PER_MONTH, fuller=False):
        key = self.keys.get('BRIGHTDATA_API_KEY')
        if key is None:
            raise LimitReached('No key for the everyday price service')
        left = providers.brightdata_credits_left(self.client, key)
        if left is not None and left <= limits.BRIGHTDATA_KEEP_FREE:
            raise LimitReached('The free price checks for this month are used up')
        today = f'{utc_now():%Y-%m-%d}'
        uses = (f'brightdata:{providers.month()}', limit), (f'brightdata:{today}', limits.BRIGHTDATA_PER_DAY)
        if fuller and self._take(*uses, (f'fuller:{today}', limits.FULLER_PER_DAY)):
            try:
                return providers.brightdata(self.client, key, asin, fuller=True)
            except CheckFailed as error:
                self.out(f'{asin}: fuller reply failed, {error}. Asking for the everyday one.')
        if not self._take(*uses):
            raise LimitReached('The free price checks for now are used up')
        return providers.brightdata(self.client, key, asin)

    def confirm(self, asin, pin, user_id):
        """Look again at one PIN code: Clair first, then ASA. None when neither could answer."""
        for name, key_name, ask, total, share in (
                ('clair', 'CLAIR_API_KEY', providers.clair, limits.CLAIR_IN_TOTAL, limits.CLAIR_PER_USER),
                ('asa', 'ASA_API_KEY', providers.asa, limits.ASA_IN_TOTAL, limits.ASA_PER_USER)):
            key = self.keys.get(key_name)
            if key is None or not self._take((f'{name}:all', total), (f'{name}:user:{user_id}', share)):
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
            .where(TrackerWatch.item_id == item_id, User.status == AccountStatus.ACTIVE, TrackerWatch.paused.is_(False),
                   self._reachable())
            .order_by(TrackerWatch.created_at, TrackerWatch.id)).all()

    def check(self, item_id, *, limit=limits.BRIGHTDATA_PER_MONTH, scheduled=False):
        """Check one product for everyone watching it. Raises CheckFailed when there is no clear answer."""
        with self._scope() as session:
            item = session.get(TrackerItem, item_id)
            if item is None:
                raise CheckFailed('The product is no longer tracked')
            asin, first = item.asin, item.checked_at is None
            amazon = not shops.is_flipkart(asin)  # Only Amazon has a fuller reply.
            fuller = amazon and scheduled and not first and self._fuller_due(session, item_id)
        try:
            seen = self.fetch(asin, limit=limit, fuller=fuller)
        except LimitReached:
            raise
        except CheckFailed:
            with self._scope() as session:
                session.execute(update(TrackerItem).where(TrackerItem.id == item_id).values(
                    failures=TrackerItem.failures + 1, next_check_at=self._next(session)))
            raise
        # Ask about PIN codes before saving, using the same people and prices the decision is based on.
        with self._scope() as session:
            item = session.get(TrackerItem, item_id)
            if item is None:
                raise CheckFailed('The product is no longer tracked')
            asin = self._pin_down(session, item, seen)
            was_available, old_price, before = item.available, item.price, item.checked_at
            people = [(w.id, w.user_id, w.pin, w.target_price, w.pin_rejected_price,
                       decide(was_available=was_available, old_price=old_price, alerted_price=w.alerted_price,
                              target=w.target_price, seen=seen)) for w in self._watchers(session, item_id)]
            extras = self._extras(session, item_id, [p[1] for p in people], seen)
        results, answers = [], {}
        for watch_id, user_id, pin, target, rejected, decision in people:
            more = ()
            price, confirmed, new_rejected = seen.price, False, None
            alert, remember = decision.reason, decision.alerted_price
            if alert in (None, 'Price dropped') and user_id in extras:
                alert, more = extras[user_id].reason, extras[user_id].lines  # Says more than "Price dropped".
            elif alert == 'Price dropped' and pin is not None:
                pass  # Small drops are common, so they do not spend PIN credit.
            elif alert and pin is not None:
                if rejected is not None and seen.price >= rejected:
                    alert, remember, new_rejected = None, None, rejected
                else:
                    if pin not in answers:
                        answers[pin] = self.confirm(asin, pin, user_id)
                    local = answers[pin]
                    if local is not None:
                        if local.available and (target is None or local.price <= target or alert == 'Back in stock'):
                            price, confirmed = local.price, True
                        else:
                            alert, remember, new_rejected = None, None, seen.price
            message = alert and alert_text(alert, asin, seen.name, price, target, pin, confirmed, more)
            results.append((watch_id, target, pin, message, remember, new_rejected))
        with self._scope() as session:
            # People first, as everywhere: someone who is closing their account must not stop this check for the others.
            session.execute(select(User.id).where(User.id.in_(select(TrackerWatch.user_id).where(TrackerWatch.item_id == item_id)
                .union(select(TrackerPurchase.user_id).where(TrackerPurchase.item_id == item_id)))).order_by(User.id)
                .with_for_update(read=True, key_share=True))
            item = session.scalar(select(TrackerItem).where(TrackerItem.id == item_id).with_for_update())
            if item is None:
                raise CheckFailed('The product is no longer tracked')
            if item.checked_at != before:
                return seen  # Another check finished first and already handled the alerts.
            now = utc_now()
            item.name, item.available, item.checked_at = seen.name, seen.available, now
            # A new product is checked again in the next run, for what only the fuller reply has.
            item.next_check_at, item.failures = now if first and amazon else self._next(session, now), 0
            if seen.available:  # Keep the last known price while out of stock.
                item.price, item.list_price = seen.price, seen.list_price
            item.image_url = seen.image_url or item.image_url
            item.rating = seen.rating if seen.rating is not None else item.rating
            item.ratings_count = seen.ratings_count if seen.ratings_count is not None else item.ratings_count
            session.add(TrackerPrice(item_id=item_id, checked_at=now, price=seen.price, available=seen.available))
            if seen.details:
                self._keep_details(session, item_id, now, seen.details)
            for watch_id, target, pin, message, remember, new_rejected in results:
                watch = session.scalar(select(TrackerWatch).where(TrackerWatch.id == watch_id).with_for_update())
                if watch is None or watch.target_price != target or watch.pin != pin:
                    continue  # Removed or changed meanwhile: the next check decides again.
                watch.alerted_price, watch.pin_rejected_price = remember, new_rejected
                if message:
                    session.add(TrackerAlert(user_id=watch.user_id, message=message))
            if seen.available:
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
    def _extras(session, item_id, user_ids, seen):
        """What people turned on themselves, as {user: Extra}. Reads only what earlier checks saved."""
        wanted = session.scalars(select(TrackerChoices).where(TrackerChoices.user_id.in_(user_ids),
            or_(TrackerChoices.lowest, TrackerChoices.big_drop, TrackerChoices.new_seller))).all() if seen.available else []
        if not wanted:
            return {}
        rows = session.execute(select(TrackerPrice.checked_at, TrackerPrice.price).where(TrackerPrice.item_id == item_id)
                               .order_by(TrackerPrice.checked_at)).all()
        sellers = session.scalars(select(TrackerFact.seller).where(TrackerFact.item_id == item_id,
            TrackerFact.seller.is_not(None)).order_by(TrackerFact.checked_at)).all()
        found = {w.user_id: choices.extra(w, price=seen.price, seller=(seen.details or {}).get('seller'), rows=rows,
                                          sellers=sellers, now=utc_now()) for w in wanted}
        return {user_id: extra for user_id, extra in found.items() if extra}

    @staticmethod
    def _fuller_due(session, item_id):
        saved = session.get(TrackerDetail, item_id)
        last = saved and saved.data.get('more')
        return not last or datetime.fromisoformat(last['at']) < utc_now() - timedelta(days=limits.FULLER_EVERY_DAYS)

    @staticmethod
    def _keep_details(session, item_id, now, found):
        if 'more' in found:
            found = found | {'more': found['more'] | {'at': now.isoformat()}}
        saved = session.get(TrackerDetail, item_id)
        if saved is None:
            session.add(TrackerDetail(item_id=item_id, data=found, checked_at=now))
        else:
            saved.data, saved.checked_at = details.merge(saved.data, found), now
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
        bought it or removed it."""
        item = session.scalar(select(TrackerItem).where(TrackerItem.asin == insight.alert_product(alert.message)))
        if item is None:
            return None, None, None, None
        watch = session.scalar(select(TrackerWatch).where(TrackerWatch.user_id == alert.user_id, TrackerWatch.item_id == item.id))
        lowest = session.scalar(select(func.min(TrackerPrice.price)).where(TrackerPrice.item_id == item.id))
        detail = session.get(TrackerDetail, item.id)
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
                    mail.post(self._scope, self.client, self.keys, email, subject, content, emails.uses(alert.user_id))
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
