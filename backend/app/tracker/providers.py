"""The price services. Each function returns one Reading or raises CheckFailed.

Which one is asked, in this order (see Checker.read and Checker.confirm):
  The first look at a new product, while somebody waits: Scrape.do (Amazon) or SerpApi (Flipkart), then Bright Data.
  Every other check: Bright Data. When it has no answer: Scrape.do or SerpApi, and their price alone never starts an alert.
  A PIN code before an alert: Scrape.do, then Clair, then Amazon Scraper API (ASA) for Amazon, SerpApi for Flipkart.
Clair and ASA have credit that never comes back, so they are only used for alerts. Error messages never hold a key.
"""
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
import logging
import os
from pathlib import Path
import re
from time import sleep

from dotenv import dotenv_values
import httpx2

from . import details, shops

KEY_NAMES = ('BRIGHTDATA_API_KEY', 'SCRAPEDO_API_KEY', 'SERPAPI_API_KEY', 'CLAIR_API_KEY', 'ASA_API_KEY', 'TELEGRAM_BOT_TOKEN',
             'BREVO_API_KEY', 'MAIL_FROM', 'TELEGRAM_BOT', 'GITHUB_START_KEY')
KEY_FILE = Path(__file__).resolve().parents[3] / '.local-operations' / 'price-watch' / 'settings.env'
BRIGHTDATA = 'https://api.brightdata.com'
BRIGHTDATA_DATASET = 'gd_lwhideng15g8jg63s7'  # "Products Global": every Amazon country
BRIGHTDATA_FULLER = 'gd_l7q7dkf244hwjntr0'  # Adds buyers' topics and other prices, but has no star breakdown
BRIGHTDATA_FLIPKART = 'gd_miclurf22isv1rslin'
ANY_PIN = '110001'  # For Scrape.do when nobody's PIN code is meant. Without one it takes a different place each time.
QUICK_SECONDS = 12  # The quick services answer in 2 to 4. After this the next one is asked.
SNAPSHOT_TRIES, SNAPSHOT_WAIT_SECONDS = 30, 10  # Most answers take 15 seconds, but some good ones took over four minutes.


class CheckFailed(Exception):
    """A message that is safe to log and show."""


class WrongLink(CheckFailed):
    """The link itself is the problem, so the same try again does not help. The message says what does."""


class Refused(CheckFailed):
    """The service read the request and said no, so nothing happened. `answer` may hold private text: never log it."""
    def __init__(self, message, answer):
        super().__init__(message)
        self.answer = answer


@dataclass(frozen=True)
class Reading:
    name: str
    available: bool
    price: Decimal | None
    list_price: Decimal | None = None
    image_url: str | None = None
    rating: Decimal | None = None
    ratings_count: int | None = None
    code: str | None = None  # Flipkart's full code, when only its address was known.
    details: dict = field(default_factory=dict, compare=False)  # See details.py. Never decides an alert.


def load_keys(environ=None, key_file=KEY_FILE):
    """Hosted: environment variables. On this PC: the private settings.env file."""
    environ = os.environ if environ is None else environ
    saved = dotenv_values(key_file, interpolate=False) if key_file.is_file() else {}
    return {name: value for name in KEY_NAMES if (value := (environ.get(name) or saved.get(name) or '').strip())}


def http_client():
    # The library logs full addresses, and Telegram and ASA addresses contain a key.
    logging.getLogger('httpx2').setLevel(logging.WARNING)
    # Only failed connections are retried: a request that was sent is never paid for twice.
    return httpx2.Client(transport=httpx2.HTTPTransport(retries=2, trust_env=False), trust_env=False,
                         follow_redirects=False, timeout=httpx2.Timeout(90, connect=10))


def request_json(service, client, method, url, **options):
    try:
        response = client.request(method, url, **options)
    except httpx2.HTTPError as error:
        # The original error can contain the address, and some addresses contain a key.
        raise CheckFailed(f'{service} could not be reached ({type(error).__name__})') from None
    if response.status_code not in (200, 201, 202):
        reason = {401: 'did not accept the key', 403: 'did not accept the key', 404: 'has no such product',
                  429: 'has no credit left or is getting requests too fast'}.get(response.status_code)
        message = f'{service} {reason or f"answered with error {response.status_code}"}'
        raise Refused(message, response.text[:500]) if response.status_code == 400 else CheckFailed(message)
    try:
        return response.status_code, response.json()
    except ValueError:
        raise CheckFailed(f'{service} sent an unreadable answer') from None


def money(value):
    if value is None or value == '' or isinstance(value, bool):
        return None
    try:
        amount = Decimal(re.sub(r'[₹,\s]|INR', '', str(value)))
        amount = amount.quantize(Decimal('.01'))
    except InvalidOperation:
        raise CheckFailed('The price could not be read') from None
    if not 0 <= amount < 10**9:
        raise CheckFailed('The price could not be read')
    return amount or None  # Amazon shows 0 when there is no offer.


def in_stock(text):
    text = str(text or '').strip().casefold()
    if re.search(r'unavailable|out of stock|not available', text):
        return False
    if re.search(r'\bin stock\b|left in stock|^available', text):
        return True
    return None


def reading(service, asin, item, *, price, list_price, available, image, count):
    if type(item) is not dict or item.get('asin') != asin:
        raise CheckFailed(f'{service} answered about a different product')
    name = str(item.get('title') or '').strip()
    price = money(price)
    if not name or (price is not None and item.get('currency') not in ('INR', '₹')):
        raise CheckFailed(f'{service} did not send a name and a price in rupees')
    if available is None or (available and price is None):
        raise CheckFailed(f'{service} did not clearly show price and stock')
    try:
        rating = Decimal(str(item['rating'])).quantize(Decimal('.1'))
        rating = rating if 0 < rating <= 5 else None
    except (KeyError, InvalidOperation):
        rating = None
    try:
        list_price = money(list_price)
    except CheckFailed:
        list_price = None
    return Reading(name[:512], available, price if available else None,
        list_price if price is not None and list_price is not None and list_price > price else None,
        image if isinstance(image, str) and image.startswith('https://') and len(image) <= 2048 else None,
        rating, count if type(count) is int and count >= 0 else None)


def brightdata(client, key, asin, *, fuller=False, wait=sleep, again=None):
    """again: whether a second request may be sent, asked only when the first one is slow. See scrape()."""
    if shops.is_flipkart(asin):
        return flipkart(asin, scrape(client, key, BRIGHTDATA_FLIPKART, asin, wait, again))
    item = scrape(client, key, BRIGHTDATA_FULLER if fuller else BRIGHTDATA_DATASET, asin, wait, again)
    if item.get('asin') != asin and shops.CODE.fullmatch(str(item.get('asin'))):  # Amazon forwards some old links.
        raise WrongLink('Amazon opens a different product for this link. Open it, choose the product you want, and add the link of that page')
    available = in_stock(item.get('availability'))
    if available is None and type(item.get('is_available')) is bool:
        available = item['is_available']
    seen = reading('Bright Data', asin, item, price=item.get('final_price'), list_price=item.get('initial_price'),
                   available=available, image=item.get('image_url') or item.get('image'), count=item.get('reviews_count'))
    return replace(seen, details=details.read_fuller(item) if fuller else details.read(item))


def flipkart(code, item):
    address, _, chosen = code.partition('-')
    variant = item.get('variant_id')
    if item.get('sku') != address.removeprefix('itm').upper() or (chosen and variant != chosen):
        raise CheckFailed('Bright Data answered about a different product')
    found = details.read_flipkart(item)
    same = {'asin': code, 'title': item.get('name'), 'currency': item.get('currency'), 'rating': item.get('average_customer_review')}
    seen = reading('Bright Data', code, same, price=item.get('price'), list_price=item.get('list_price'),
                   available={1: True, 2: False}.get(item.get('availability')), image=next(iter(found.get('photos', ())), None),
                   count=item.get('number_of_customer_ratings'))
    known = isinstance(variant, str) and re.fullmatch('[A-Z0-9]{16}', variant)
    return replace(seen, details=found, code=f'{address}-{variant}' if known else None)


def scrape(client, key, dataset, code, wait, again=None):
    headers = {'Authorization': f'Bearer {key}'}

    def ask():
        """The answer and None, or None and the number to fetch it with later. That comes after a minute."""
        status, body = request_json('Bright Data', client, 'POST', f'{BRIGHTDATA}/datasets/v3/scrape', headers=headers,
            params={'dataset_id': dataset, 'format': 'json', 'include_errors': 'true'},
            json=[{'url': shops.url(code)}])
        if status != 202:
            return body, None
        snapshot = body.get('snapshot_id') if type(body) is dict else None
        if not isinstance(snapshot, str) or not re.fullmatch(r'[A-Za-z0-9_]{1,80}', snapshot):
            raise CheckFailed('Bright Data sent an unreadable answer')
        return None, snapshot

    def fetch(snapshots):
        for _ in range(SNAPSHOT_TRIES):  # Slow products finish in the background. Reading the result is free.
            wait(SNAPSHOT_WAIT_SECONDS)
            for snapshot in snapshots:
                status, body = request_json('Bright Data', client, 'GET', f'{BRIGHTDATA}/datasets/v3/snapshot/{snapshot}',
                                            headers=headers, params={'format': 'json'})
                if status == 200:
                    return body
        raise CheckFailed('Bright Data took too long')

    body, snapshot = ask()
    if snapshot:
        slow = [snapshot]
        if again is not None and again():  # It is chance which request is slow, so a second one is usually there first.
            try:
                body, second = ask()
                slow = [snapshot, second] if second else []
            except CheckFailed:
                pass  # The first one is still on its way.
        if slow:
            body = fetch(slow)
    item = body[0] if type(body) is list and body else body
    if type(item) is dict and item.get('error_code') == 'dead_page':
        raise WrongLink('The shop has no page for this link. Look at the link again, and add the product with the right one')
    if type(item) is not dict or item.get('error') or item.get('error_code'):
        raise CheckFailed('Bright Data could not open the product page')
    return item


def brightdata_credits_left(client, key):
    """Real free credits left this month, or None when this key may not see billing."""
    try:
        _, body = request_json('Bright Data', client, 'GET', f'{BRIGHTDATA}/trials/free_tier',
                               headers={'Authorization': f'Bearer {key}'})
    except CheckFailed:
        return None
    if type(body) is not dict or type(body.get('left_credits')) is not int:
        return None
    return body['left_credits'] if body.get('is_enabled') is True else 0


def clair(client, key, asin, pin):
    _, body = request_json('Clair', client, 'GET', 'https://api.clair.im/v1/amazon/product',
        headers={'Authorization': f'Bearer {key}'}, params={'asin': asin, 'country': 'in', 'zip_code': pin})
    item = body.get('product') if type(body) is dict else None
    if type(item) is not dict or not str(item.get('delivery_location') or '').strip().endswith(pin):
        raise CheckFailed('Clair did not check the requested PIN code')
    return reading('Clair', asin, item, price=item.get('price'), list_price=item.get('original_price'),
                   available=in_stock(item.get('availability')), image=item.get('image_url'),
                   count=item.get('ratings_count'))


def asa(client, key, asin, pin):
    # This service only accepts its key in the address, so the address must never be logged.
    _, body = request_json('Amazon Scraper API', client, 'GET', 'https://api.amazonscraperapi.com/api/v1/amazon/product',
        params={'query': asin, 'domain': 'in', 'zip_code': pin, 'api_key': key})
    location = body.get('delivery_location') if type(body) is dict else None
    if type(location) is not dict or location.get('zip_code') != pin:
        raise CheckFailed('Amazon Scraper API did not check the requested PIN code')
    images = body.get('images')
    price = body.get('price_buybox') if body.get('price_buybox') is not None else body.get('price')
    return reading('Amazon Scraper API', asin, body, price=price, list_price=body.get('price_strikethrough'),
                   available=in_stock(body.get('stock')), image=images[0] if type(images) is list and images else None,
                   count=body.get('reviews_count'))


def scrapedo(client, key, asin, pin=None):
    """Without a PIN code it is a price for everybody, which needs proof of the product: for a link that Amazon forwards
    to another product, this service repeats the code it was asked for. Only the page's own details name the real one."""
    everybody, pin = pin is None, pin or ANY_PIN
    # The key goes in the address here too, so the address must never be logged.
    _, body = request_json('Scrape.do', client, 'GET', 'https://api.scrape.do/plugin/amazon/pdp',
        params={'token': key, 'asin': asin, 'geocode': 'in', 'zipcode': pin}, **({'timeout': QUICK_SECONDS} if everybody else {}))
    lines = body.get('shipping_info') if type(body) is dict else None
    # The page's own words, such as "Deliver to Kolkata 700001".
    if type(lines) is not list or not any(re.match(rf'Deliver(?:ing)? to\b.*(?<!\d){pin}(?!\d)', str(line)) for line in lines):
        raise CheckFailed('Scrape.do did not check the requested PIN code')
    shown = body['technical_details'].get('ASIN') if type(body.get('technical_details')) is dict else None
    if shown != asin and (everybody or shown):
        raise CheckFailed('Scrape.do did not show that this is the right product')
    if body.get('buybox_condition') not in (None, 'NEW'):
        raise CheckFailed('Scrape.do only found a used one')
    # It can send a price for something that is sold out, so only in_stock decides.
    found = details.read_scrapedo(body)
    seen = reading('Scrape.do', asin, body | {'title': body.get('name')}, price=body.get('price'), list_price=body.get('list_price'),
                   available=body.get('in_stock') if type(body.get('in_stock')) is bool else None,
                   image=next(iter(found.get('photos', ())), body.get('thumbnail')), count=body.get('total_ratings'))
    return replace(seen, details=found)


def serpapi(client, key, code, pin=None):
    """Flipkart for one PIN code. "Not delivered there" counts as sold out, because this person cannot buy it.
    Without a PIN code only the stock counts."""
    chosen = code.partition('-')[2]
    if not chosen:
        raise CheckFailed('SerpApi needs the exact colour or size')
    _, body = request_json('SerpApi', client, 'GET', 'https://serpapi.com/search.json',
        params={'engine': 'flipkart_product', 'product_id': chosen, 'api_key': key} | ({'delivery_zip': pin} if pin else {}),
        **({} if pin else {'timeout': QUICK_SECONDS}))
    asked = body.get('search_information') if type(body) is dict else None
    item = body.get('product_results') if type(body) is dict else None
    if pin and (type(asked) is not dict or str(asked.get('delivery_zip')) != pin):
        raise CheckFailed('SerpApi did not check the requested PIN code')
    if type(item) is not dict or item.get('product_id') != chosen:
        raise CheckFailed('SerpApi answered about a different product')
    stock, delivered = in_stock(item.get('stock')), item.get('deliverable') if pin else True
    available = False if stock is False or delivered is False else True if stock and delivered is True else None
    same = {'asin': code, 'title': item.get('title'), 'rating': item.get('rating'),
            'currency': '₹' if str(item.get('price') or '').startswith('₹') else None}
    found = details.read_serpapi(item)
    seen = reading('SerpApi', code, same, price=item.get('extracted_price'), list_price=item.get('extracted_old_price'),
                   available=available, image=next(iter(found.get('photos', ())), None), count=item.get('ratings_count'))
    return replace(seen, details=found)


def month(now=None):
    return f'{now or datetime.now(UTC):%Y-%m}'
