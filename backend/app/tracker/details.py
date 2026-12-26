"""Everything else the everyday check already brings: photos, specifications, seller, sales rank.

None of it decides an alert, so anything odd is left out and never makes a price check fail.
"""
import re
from unicodedata import normalize
from urllib.parse import urlsplit

PHOTO_HOSTS = {'m.media-amazon.com', 'images-eu.ssl-images-amazon.com', 'rukmini1.flixcart.com', 'rukmini2.flixcart.com', 'rukminim1.flixcart.com', 'rukminim2.flixcart.com'}
# Shown elsewhere on the page, or long postal addresses nobody shops by.
SKIP_SPEC = re.compile(r'contact|best sellers rank|customer reviews|^asin$|unit of measure|^date first'
                       r'|^manufacturer$|^number of (items|packs)$|^item type name$|^global trade|^unit count$', re.I)
LARGEST = 2**31 - 1
ABOUT = 1500  # Letters. Some sellers write pages.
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


def about(value):
    """The shop's own text about a product, up to the end of a sentence."""
    text = words(value, 5000)
    if text is None or len(text) <= ABOUT:
        return text
    end = max(text.rfind(mark, 0, ABOUT) for mark in ('. ', '! ', '? '))
    return text[:end + 1] if end > ABOUT // 3 else text[:ABOUT].rsplit(' ', 1)[0] + '…'


def first_text(pairs):
    """Bright Data shifts Flipkart's table by one, so its first name is the text about the product, when there is one."""
    first = pairs[0].get('key') if type(pairs) is list and pairs and type(pairs[0]) is dict else None
    return about(first) if isinstance(first, str) and len(first) >= 60 and not first.casefold().startswith('warranty') else None


def chosen(item):
    """Which colour or size this is, in the shop's words. Flipkart lists them for all versions, in the same order as their codes."""
    versions, names = item.get('variants'), item.get('variants_attributes')
    if type(versions) is not list or type(names) is not list or len(versions) != len(names):
        return []
    for version, name in zip(versions, names):
        if type(version) is dict and type(name) is dict and version.get('variant_id') and version['variant_id'] == item.get('variant_id'):
            if version.get('sku') != name.get('sku_variant_option') or type(name.get('attributes_dict')) is not list:
                return []
            pairs = [(words(entry.get('key'), 40), words(entry.get('value'), 120)) for entry in name['attributes_dict'] if type(entry) is dict]
            return [['Colour' if key == 'Color' else key, value] for key, value in pairs if key and value][:4]
    return []


def read_flipkart(item):
    """Its specifications arrive with names and values mixed up, so they are left out. Checker.with_specs() gets them once."""
    path = [entry.get('category') for entry in item['breadcrumbs'] if type(entry) is dict] if type(item.get('breadcrumbs')) is list else []
    highlights = words(item.get('features'), 1200)
    found = {
        'photos': [link for link in lines(item.get('image_urls'), 12, 500) if photo(link)],
        'features': lines(highlights.split(', '), 12, 200) if highlights else [],
        'about': first_text(item.get('attributes')),
        'seller': words(item.get('seller_name'), 200),
        'brand': words(item.get('brand'), 120),
        'path': lines(path, 9, 120)[1:],  # The first one is "Home".
        'chosen': chosen(item),
    }
    return {name: value for name, value in found.items() if value}


def named(value):
    return lines([entry.get('name') for entry in value if type(entry) is dict], 8, 120) if type(value) is list else []


def read_scrapedo(item):
    """For the first look at a product. The everyday reply brings the rest within an hour."""
    photos, table = item.get('images'), item.get('technical_details')
    found = {
        'photos': [link for link in lines([entry.get('url') for entry in photos if type(entry) is dict], 12, 500) if photo(link)] if type(photos) is list else [],
        'features': lines(item.get('about_item'), 12, 600),
        'specs': specs([{'type': name, 'value': value} for name, value in table.items()] if type(table) is dict else None),
        'seller': words(item.get('sold_by'), 200),
        'brand': words(item.get('brand'), 120),
        'path': named(item.get('category_path')),
    }
    return {name: value for name, value in found.items() if value}


def picked(value):
    """Which colour or size this is, in the same form as chosen()."""
    found = [(words(kind.get('title'), 40), words(entry.get('name'), 120)) for kind in value if type(kind) is dict and type(kind.get('items')) is list
             for entry in kind['items'] if type(entry) is dict and entry.get('selected') is True] if type(value) is list else []
    return [['Colour' if name == 'Color' else name, text] for name, text in found if name and text][:4]


def read_serpapi(item):
    """The same for Flipkart. It sends small photos, and the shop has each of them in full size."""
    groups = item.get('specifications')
    rows = [row for group in groups if type(group) is dict and type(group.get('items')) is list for row in group['items'] if type(row) is dict] if type(groups) is list else []
    found = {
        'photos': [link for link in (re.sub(r'/image/\d+/\d+/(.+?)(?:\?q=\d+)?$', r'/image/1000/1000/\1?q=90', small)
                                     for small in lines(item.get('thumbnails'), 12, 500)) if photo(link)],
        'features': lines(item.get('highlights'), 12, 200),
        'about': about(item.get('description')),
        'specs': specs([{'type': row.get('name'), 'value': row.get('value')} for row in rows]),
        'seller': words(item['seller'].get('name'), 200) if type(item.get('seller')) is dict else None,
        'brand': words(item.get('brand'), 120),
        'path': named(item.get('categories')),
        'chosen': picked(item.get('variants')),
    }
    return {name: value for name, value in found.items() if value}


def rupees(value):
    return f'{value:.2f}' if type(value) in (int, float) and 0 < value < 10**9 else None


def topics(value):
    """What buyers write about, counted by Amazon. Fewer than five comments say little."""
    found = {}
    for entry in value if type(value) is list else []:
        if type(entry) is not dict:
            continue
        name = words(entry.get('topic'), 60)
        liked, disliked = number(entry.get('positive_mentions_count')), number(entry.get('negative_mentions_count'))
        if name and None not in (liked, disliked) and liked + disliked >= 5:
            found.setdefault(name, {'name': name, 'liked': liked, 'disliked': disliked,
                                    'about': words(entry.get('topic_description'), 400)})
    return sorted(found.values(), key=lambda topic: -topic['liked'] - topic['disliked'])[:10]


def shops(value, ratings_count):
    """Other sellers of the same product, cheapest first."""
    found = {}
    for entry in value if type(value) is list else []:
        if type(entry) is not dict:
            continue
        name, price, count = words(entry.get('seller_name'), 120), rupees(entry.get('price')), number(entry.get('num_of_ratings'), 1)
        score = entry.get('seller_rating')
        # The first shop sometimes carries the ratings of the product instead of its own.
        known = count and count != ratings_count and type(score) in (int, float) and 0 < score <= 5
        if name and price and entry.get('condition') == 'New':
            found.setdefault(name, {'name': name, 'price': price, 'rating': round(score, 1) if known else None,
                                    'ratings': count if known else None})
    return sorted(found.values(), key=lambda shop: float(shop['price']))[:8]


def versions(value):
    found = {}
    for entry in value if type(value) is list else []:
        if type(entry) is dict and entry.get('currency') == 'INR' and options([entry]) and (price := rupees(entry.get('price'))):
            found.setdefault(entry['asin'], price)
    return [{'asin': asin, 'price': price} for asin, price in found.items()][:24]


def read_fuller(item):
    """The fuller reply holds the same things and these. It is asked for less often, so they carry their own date."""
    found = read(item)
    more = {'topics': topics(item.get('customers_say_topics')), 'shops': shops(item.get('other_sellers_prices'), item.get('reviews_count')),
            'versions': versions(item.get('variations')), 'returned': item.get('is_frequently_returned_item_badge') is True}
    if more['shops']:
        found['sellers'] = max(found.get('sellers', 0), len(more['shops']))  # Its own count is often too low.
    return found | {'more': more}


def merge(old, new):
    """Things that stay true are kept when a reply leaves them out; things that change are not."""
    kept = {name: old[name] for name in ('photos', 'features', 'about', 'specs', 'stars', 'options', 'brand', 'path', 'more', 'chosen') if name in old}
    result = kept | new
    if len(old.get('specs', ())) > len(new.get('specs', ())):
        result['specs'] = old['specs']  # Some replies hold only the first few rows.
    if 'more' in old and 'more' in new and not new['more']['topics']:
        result['more'] = new['more'] | {'topics': old['more']['topics']}
    return result
