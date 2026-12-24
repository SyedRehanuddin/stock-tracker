"""Plain answers from our own saved prices: is this a good price, and what changed?"""
from datetime import timedelta, timezone
from decimal import Decimal
import re
from statistics import median

INDIA = timezone(timedelta(hours=5, minutes=30))
WINDOW_DAYS = 90
DAYS_NEEDED = 14
CLOSE = Decimal('.03')  # Within 3% of the usual price is the usual price.


def good_price(rows, *, price, available, list_price):
    """rows: (checked_at, price) of the last 90 days, oldest first. Uses one price per day in India."""
    daily = {at.astimezone(INDIA).date(): paid for at, paid in rows if paid is not None}
    seen = [paid for _, paid in rows if paid is not None]
    answer = {'kind': 'none', 'days': len(daily), 'days_needed': DAYS_NEEDED, 'usual': None, 'lowest': None,
              'highest': None, 'list_price_seen': None}
    if not seen:
        return answer
    answer.update(lowest=min(seen), highest=max(seen))
    early = len(daily) < DAYS_NEEDED
    if not early:
        usual = answer['usual'] = Decimal(median(daily.values())).quantize(Decimal('.01'))
        if list_price is not None:
            answer['list_price_seen'] = max(seen) >= list_price
    if not available or price is None:
        return answer
    if early:
        answer['kind'] = 'early'
    elif price < usual * (1 - CLOSE):
        answer['kind'] = 'lowest' if price <= min(seen) else 'low'
    else:
        answer['kind'] = 'high' if price > usual * (1 + CLOSE) else 'usual'
    return answer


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
    found = re.search(r'/dp/([A-Z0-9]{10})\b', message)
    return found and found[1]
