"""The messages a person can turn on besides the target price and restocks, and the hours when nothing is sent.

Everything here is off until someone turns it on. The rules read only prices that were saved anyway, so they
cost no extra checks, and they never look a price up for a PIN code, because those lookups are few.
"""
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import select

from . import cards, compare, shops
from .insight import INDIA
from .models import TrackerChoices, TrackerItem, TrackerPrice, TrackerWatch

LOWEST_AFTER_DAYS = 7  # Before that, almost every small drop would be "the lowest".
WEEK = timedelta(days=7)
SUMMARY_DAY, SUMMARY_HOUR = 6, 10  # Sunday at 10 in the morning in India
SUMMARY_LATE = timedelta(hours=24)


# When to send something. Rows are (checked_at, price) from before this check, oldest first.

def lowest_yet(rows, price):
    """How many days we have prices for, when this one is below all of them. Otherwise None."""
    paid = [(at, was) for at, was in rows if was is not None]
    days = len({at.astimezone(INDIA).date() for at, _ in paid})
    return days if days >= LOWEST_AFTER_DAYS and price < min(was for _, was in paid) else None


def big_drop(rows, price, now):
    """The highest price of the last 7 days, when this one is the first to be 10% (or 20%, 30%...) below it."""
    paid = [was for at, was in rows if was is not None and at > now - WEEK]
    if not paid:
        return None
    top = max(paid)
    since = paid[len(paid) - 1 - paid[::-1].index(top):]
    steps = lambda amount: int((top - amount) * 10 / top)  # noqa: E731
    return top if steps(price) > steps(min(since)) else None


def seller_before(sellers, seller):
    """The last seller, when this one was never seen on the product. sellers: all earlier ones, oldest first."""
    known = [name for name in sellers if name]
    if not seller or not known or seller.casefold() in {name.casefold() for name in known}:
        return None
    return known[-1]


@dataclass(frozen=True)
class Extra:
    reason: str
    lines: list


def extra(wanted, *, price, seller, rows, sellers, now):
    """One message at most for each check, however many of the choices fit.
    price: None when the price itself is no news, because another shop asks less."""
    reasons, lines = [], []
    if price is not None and wanted.lowest and (days := lowest_yet(rows, price)):
        reasons.append('Lowest price so far')
        lines.append(f'In {days} days of checks it never cost less')
    if price is not None and wanted.big_drop and (top := big_drop(rows, price, now)):
        reasons.append(f'Price down {int((top - price) * 100 / top)}% this week')
        lines.append(f'Highest in the last 7 days: ₹{top:,.2f}')
    if wanted.new_seller and (before := seller_before(sellers, seller)):
        reasons.append('New seller')
        lines.append(f'{cards.NOW_SOLD_BY} {seller}, before by {before}')
    return Extra(reasons[0], lines) if reasons else None


def is_quiet(start, end, now):
    if start is None or end is None:
        return False
    hour = now.astimezone(INDIA).hour
    return start <= hour < end if start < end else hour >= start or hour < end


def quiet_people(session, now):
    return [user_id for user_id, start, end in session.execute(select(TrackerChoices.user_id, TrackerChoices.quiet_from,
        TrackerChoices.quiet_until).where(TrackerChoices.quiet_from.is_not(None))) if is_quiet(start, end, now)]


# The weekly summary

def last_summary_time(now):
    here = now.astimezone(INDIA)
    at = here.replace(hour=SUMMARY_HOUR, minute=0, second=0, microsecond=0) - timedelta(days=(here.weekday() - SUMMARY_DAY) % 7)
    return at if at <= here else at - WEEK


def week_line(item, target, rows, now, at=''):
    """What one product did. rows: its checks of the last 7 days, oldest first. at: such as ` at Flipkart`."""
    paid = [(at, was) for at, was in rows if was is not None]
    old = '' if now - item.checked_at < timedelta(days=1) else f' Last checked {cards.moment(item.checked_at)}.'
    if not item.available or item.price is None:
        return 'Sold out.' + (f' The last price was {cards.inr(item.price)}.' if item.price is not None else '') + old
    words = cards.inr(item.price) + at
    if paid:
        start, first = paid[0]
        since = 'this week' if now - start >= timedelta(days=6) else f'since {start.astimezone(INDIA):%A}'
        change = item.price - first
        words += f', no change {since}.' if change == 0 else f', {"up" if change > 0 else "down"} {cards.inr(abs(change))} {since}.'
        low = min(was for _, was in paid)
        if low < min(item.price, first):
            words += f' It was {cards.inr(low)} at its lowest.'
    else:
        words += '.'
    if target is not None:
        gap = item.price - target
        words += ' At your target.' if gap == 0 else f' {cards.inr(abs(gap))} {"above" if gap > 0 else "below"} your target.'
    return words + old


def week_message(session, user_id, now):
    """The summary as one saved text, or None when there is nothing to tell. It holds no product link on
    purpose: the Updates page takes such a link to mean that a message is about that one product."""
    found = session.execute(select(TrackerWatch, TrackerItem).join(TrackerItem, TrackerItem.id == TrackerWatch.item_id)
        .where(TrackerWatch.user_id == user_id, TrackerWatch.paused.is_(False), TrackerItem.checked_at.is_not(None))
        .order_by(TrackerWatch.created_at, TrackerWatch.id)).all()
    if not found:
        return None
    parts = [f'{cards.WEEK}\n{len(found)} product{"" if len(found) == 1 else "s"}']
    for watch, item in found:
        other = session.get(TrackerItem, watch.other_id) if watch.other_id else None
        both = [item, other] if other else [item]
        rows = [session.execute(select(TrackerPrice.checked_at, TrackerPrice.price).where(TrackerPrice.item_id == one.id,
            TrackerPrice.checked_at > now - WEEK).order_by(TrackerPrice.checked_at)).all() for one in both]
        top = compare.best(both, now)
        parts.append(f'{cards.short_name(item.name, item.asin)}\n' + week_line(top, watch.target_price,
            compare.together(*rows) if other else rows[0], now, f' at {shops.shop(top.asin)}' if other else ''))
    return '\n\n'.join(parts)
