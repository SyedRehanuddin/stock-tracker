"""Plain answers from our own saved prices: is this a good price, and what changed?"""
from datetime import timedelta, timezone
from decimal import Decimal
from math import ceil
from statistics import median

from .shops import code_in

INDIA = timezone(timedelta(hours=5, minutes=30))
WINDOW_DAYS = 90
DAYS_NEEDED = 14
TARGET_DAYS = Decimal('.1')  # A suggested price was reached on at least one day in ten.
CLOSE = Decimal('.03')  # Within 3% of the usual price is the usual price.


def good_price(rows, *, price, available, list_price, reached=None):
    """rows: (checked_at, price) of the last 90 days, oldest first. Uses one price per day in India.
    reached: the highest price at the shop that names the list price, when the rows are from two shops."""
    daily = {at.astimezone(INDIA).date(): paid for at, paid in rows if paid is not None}
    seen = [paid for _, paid in rows if paid is not None]
    answer = {'kind': 'none', 'days': len(daily), 'days_needed': DAYS_NEEDED, 'usual': None, 'lowest': None,
              'highest': None, 'list_price_seen': None, 'target': None, 'target_days': None}
    if not seen:
        return answer
    answer.update(lowest=min(seen), highest=max(seen))
    early = len(daily) < DAYS_NEEDED
    if not early:
        usual = answer['usual'] = Decimal(median(daily.values())).quantize(Decimal('.01'))
        if list_price is not None:
            answer['list_price_seen'] = (reached or max(seen)) >= list_price
    if not available or price is None:
        return answer
    if not early and (found := fair_target(rows, price)):
        answer['target'], answer['target_days'] = found
    if early:
        answer['kind'] = 'early'
    elif price < usual * (1 - CLOSE):
        answer['kind'] = 'lowest' if price <= min(seen) else 'low'
    else:
        answer['kind'] = 'high' if price > usual * (1 + CLOSE) else 'usual'
    return answer


def fair_target(rows, price):
    """The lowest price it really had on at least one day in ten, and on how many days. None when it is that low now."""
    daily = {}
    for at, paid in rows:
        if paid is not None:
            day = at.astimezone(INDIA).date()
            daily[day] = min(paid, daily.get(day, paid))
    prices = sorted(daily.values())
    needed = max(2, ceil(len(prices) * TARGET_DAYS))
    target = prices[needed - 1] if len(prices) >= needed else None
    if target is None or target > price * (1 - CLOSE):
        return None
    return target, sum(paid <= target for paid in prices)


def price_changes(rows, since):
    """rows: (checked_at, price, available), oldest first. Yields what changed after `since`."""
    price = stock = None
    for at, now, available in rows:
        kind = None
        if stock is not None and available != stock:
            kind = 'back' if available else 'sold-out'
        elif available and price is not None and now != price:
            kind = 'price'
        if kind and at >= since:
            yield {'kind': kind, 'at': at, 'before': price, 'after': now}
        stock, price = available, now if now is not None else price


def seller_changes(rows, since):
    """rows: (checked_at, seller), oldest first."""
    last = None
    for at, seller in rows:
        if seller is None:
            continue
        if last is not None and seller != last and at >= since:
            yield {'kind': 'seller', 'at': at, 'seller_before': last, 'seller': seller}
        last = seller


def alert_product(message):
    return code_in(message)
