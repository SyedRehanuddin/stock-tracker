"""One product at two shops: which one is cheaper, their shared history, and signs that two links are not the same product.

Only rules. Nothing here reads the database or the internet.
"""
from dataclasses import dataclass
from datetime import timedelta
import re

from .shops import shop

FRESH = timedelta(hours=36)  # Every product is checked at least twice a day, so an older price means that checks fail.
FAR_APART = 1.5


def on_sale(item):
    return bool(item.available) and item.price is not None


def is_fresh(item, now):
    return item.checked_at is not None and now - item.checked_at <= FRESH


def best(items, now):
    """The shop to buy from. Never one that is sold out, nor one with an old price while the other's is new."""
    selling = [item for item in items if on_sale(item)]
    if selling:
        return min([item for item in selling if is_fresh(item, now)] or selling, key=lambda item: item.price)
    # Nothing to buy. The one that was read last says so.
    return max(items, key=lambda item: (item.checked_at is not None, item.checked_at and item.checked_at.timestamp()))


def together(first, second):
    """Two histories of (time, price or None), oldest first, as the best price at each moment."""
    known, joined = {}, []
    for at, shop_number, price in sorted([(at, 0, price) for at, price in first] + [(at, 1, price) for at, price in second],
                                         key=lambda row: row[:2]):
        known[shop_number] = price
        joined.append((at, min((p for p in known.values() if p is not None), default=None)))
    return joined


@dataclass(frozen=True)
class Offer:
    """What decide() in checker.py compares."""
    available: bool
    price: object


def offer(*prices):
    """The best of these prices. None stands for a shop where it cannot be bought."""
    found = min((price for price in prices if price is not None), default=None)
    return Offer(found is not None, found)


# Is it the same product? People decide. These are only the things that are easy to overlook.

SIZE = re.compile(r'(?<![\w.])(\d+(?:\.\d+)?)\s*-?\s*(tb|gb|kg|g|gm|grams?|ml|l|litres?|liters?|inch(?:es)?|cm|w|watts?)\b', re.I)
PACK = re.compile(r'\bpack of (\d+)|\bset of (\d+)|(?<![\w.])(\d+)[ -]?(?:pack|pcs|pieces)\b', re.I)
UNITS = {'tb': ('GB', 1024), 'gb': ('GB', 1), 'kg': ('g', 1000), 'g': ('g', 1), 'gm': ('g', 1), 'gram': ('g', 1), 'grams': ('g', 1),
         'ml': ('ml', 1), 'l': ('ml', 1000), 'litre': ('ml', 1000), 'litres': ('ml', 1000), 'liter': ('ml', 1000), 'liters': ('ml', 1000),
         'inch': ('inch', 1), 'inches': ('inch', 1), 'cm': ('cm', 1), 'w': ('W', 1), 'watt': ('W', 1), 'watts': ('W', 1)}


def sizes(name):
    found = {}
    for amount, unit in SIZE.findall(name or ''):
        kind, times = UNITS[unit.lower()]
        found.setdefault(kind, set()).add(float(amount) * times)
    for numbers in PACK.findall(name or ''):
        found.setdefault('pack', set()).add(float(next(filter(None, numbers))))
    return found


def plainly(brand):
    return re.sub(r'[^a-z0-9]', '', (brand or '').casefold())


def said(kind, amounts):
    numbers = ' and '.join(f'{amount:g}' for amount in sorted(amounts))
    return f'pack of {numbers}' if kind == 'pack' else f'{numbers} {kind}'


def doubts(mine, other, brands=(None, None)):
    """Short sentences for the person who decides whether these are the same product."""
    found = []
    first, second = map(plainly, brands)
    if first and second and first not in second and second not in first and first not in plainly(other.name) and second not in plainly(mine.name):
        found.append(f'The brands are different: {brands[0]} and {brands[1]}.')
    here, there = sizes(mine.name), sizes(other.name)
    for kind in here.keys() & there.keys():
        # Names carry other amounts too, so one list inside the other is no reason to doubt.
        if not (here[kind] <= there[kind] or there[kind] <= here[kind]):
            found.append(f'{shop(mine.asin)} says {said(kind, here[kind] - there[kind])}, {shop(other.asin)} says {said(kind, there[kind] - here[kind])}.')
    if mine.price and other.price and max(mine.price, other.price) > min(mine.price, other.price) * type(mine.price)(str(FAR_APART)):
        found.append('The prices are far apart, so one may be another version or another pack.')
    return sorted(found)
