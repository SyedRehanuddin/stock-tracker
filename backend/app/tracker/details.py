"""Everything else the everyday check already brings: photos, specifications, seller, sales rank.

None of it decides an alert, so anything odd is left out and never makes a price check fail.
"""
import re
from unicodedata import normalize
from urllib.parse import urlsplit

PHOTO_HOSTS = {'m.media-amazon.com', 'images-eu.ssl-images-amazon.com'}
# Shown elsewhere on the page, or long postal addresses nobody shops by.
SKIP_SPEC = re.compile(r'contact|best sellers rank|customer reviews|^asin$|unit of measure|^date first'
                       r'|^manufacturer$|^number of (items|packs)$|^item type name$|^global trade|^unit count$', re.I)
LARGEST = 2**31 - 1
FANCY = re.compile('[\U0001d400-\U0001d7ff]+')  # Maths letters some sellers use as bold text. Screen readers spell them out.


def words(value, limit):
    """One tidy line, or None. Drops characters PostgreSQL or a page cannot show."""
    if not isinstance(value, str):
        return None
    value = FANCY.sub(lambda found: normalize('NFKC', found[0]), value)
    value = ' '.join(''.join(c if c.isprintable() else ' ' for c in value).split())
    return value[:limit].rstrip() or None


def lines(value, count, limit):
    found = [line for entry in value if (line := words(entry, limit))] if type(value) is list else []
    return list(dict.fromkeys(found))[:count]


def number(value, least=0):
    return value if type(value) is int and least <= value <= LARGEST else None


def photo(value):
    if not isinstance(value, str) or len(value) > 500:
        return False
    try:
        address = urlsplit(value)
        return address.scheme == 'https' and address.netloc in PHOTO_HOSTS
    except ValueError:
        return False


def specs(value):
    found = {}
    for entry in value if type(value) is list else []:
        if type(entry) is not dict:
            continue
        name, text = words(entry.get('type'), 80), words(entry.get('value'), 400)
        if name and text and not SKIP_SPEC.search(name):
            found.setdefault(name, text)
    return [[name, text] for name, text in found.items()][:40]


def stars(value):
    if type(value) is not dict:
        return None
    counts = [number(value.get(f'{name}_star')) for name in ('one', 'two', 'three', 'four', 'five')]
    return counts if None not in counts and sum(counts) else None


def options(value):
    found = {}
    for entry in value if type(value) is list else []:
        if type(entry) is not dict:
            continue
        asin, name = entry.get('asin'), words(entry.get('name'), 120)
        if name and isinstance(asin, str) and re.fullmatch('[A-Z0-9]{10}', asin):
            found.setdefault(asin, name)
    return [{'asin': asin, 'name': name} for asin, name in found.items()][:24]


def rank(item, place, name):
    place, name = number(item.get(place), 1), words(item.get(name), 200)
    return {'place': place, 'name': name} if place and name else None


def read(item):
    """Only what the reply really held; a missing part has no key."""
    photos = item.get('images')
    found = {
        'photos': list(dict.fromkeys(p for p in photos if photo(p)))[:12] if type(photos) is list else [],
        'features': lines(item.get('features'), 12, 600),
        'specs': specs(item.get('product_details')),
        'stars': stars(item.get('product_rating_object')),
        'bought': number(item.get('bought_past_month'), 1),
        'rank': rank(item, 'bs_rank', 'bs_category') or rank(item, 'root_bs_rank', 'root_bs_category'),
        'seller': words(item.get('buybox_seller'), 200),
        'sellers': number(item.get('number_of_sellers'), 1),
        'delivery': lines(item.get('delivery'), 3, 160),
        'options': options(item.get('variations')),
        'brand': words(item.get('brand'), 120),
        'path': lines(item.get('categories'), 8, 120),
    }
    return {name: value for name, value in found.items() if value}


def merge(old, new):
    """Things that stay true are kept when a reply leaves them out; things that change are not."""
    kept = {name: old[name] for name in ('photos', 'features', 'specs', 'stars', 'options', 'brand', 'path') if name in old}
    result = kept | new
    if len(old.get('specs', ())) > len(new.get('specs', ())):
        result['specs'] = old['specs']  # Some replies hold only the first few rows.
    return result
