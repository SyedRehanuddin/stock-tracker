"""The tracked product list, and the results saved by tools/price_watch.py.

Installed only by the loopback development server (tools/day21_server.py), so it
needs no sign-in. Do not add it to create_app: a hosted site would expose it.
"""
from decimal import Decimal, InvalidOperation
import json
import os
from pathlib import Path
import re
from threading import Lock

from fastapi import APIRouter, Depends, HTTPException, Request
import httpx2
from pydantic import BaseModel, Field

from .products.normalization import normalize_amazon_in_product
from .providers.models import AmazonTrackingScope, TrackingMode

FOLDER = Path(__file__).resolve().parents[2] / '.local-operations' / 'price-watch'
HISTORY_SHOWN = 30
MAX_PRODUCTS = 10  # Every product costs Clair credit at each check.
_changes = Lock()


class ProductError(ValueError):
    """A message that is safe and useful to show."""


def _read(path, default):
    return json.loads(path.read_text(encoding='utf-8')) if path.exists() else default


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(value, indent=2, ensure_ascii=False), encoding='utf-8')
    os.replace(temporary, path)


def parse_target(value):
    try:
        amount = Decimal(value.replace(',', '').replace('₹', '').strip())
    except InvalidOperation:
        raise ProductError('The target price must be a number, such as 4000.') from None
    if not amount.is_finite() or not 0 < amount < 10**9 or amount != round(amount, 2):
        raise ProductError('The target price must be more than zero, with at most two decimals.')
    return amount


def expand_short_link(product, client=None):
    """Turn an amzn.in share link into the amazon.in address it points to."""
    match = re.fullmatch(r'(?:https?://)?amzn\.in/((?:d/)?[A-Za-z0-9]{4,20})/?(?:\?.*)?', product.strip())
    if match is None:
        return product
    try:
        with client or httpx2.Client(trust_env=False, follow_redirects=False, timeout=10) as http:
            return http.get(f'https://amzn.in/{match[1]}').headers.get('location', '')
    except httpx2.HTTPError:
        raise ProductError('The short Amazon link could not be opened. Try the full link.') from None


def save_product(folder, product, pin, target, *, client=None):
    try:
        asin = normalize_amazon_in_product(expand_short_link(product, client)).identity.product_id
    except ProductError:
        raise
    except ValueError:
        raise ProductError('That is not an Amazon.in product link or code.') from None
    try:
        AmazonTrackingScope(TrackingMode.PIN_SPECIFIC, pin)
    except ValueError:
        raise ProductError('The PIN code must have six digits.') from None
    entry = {'asin': asin, 'pin': pin, 'target': None if target is None else str(target)}
    with _changes:
        products = _read(folder / 'products.json', [])
        places = [i for i, p in enumerate(products) if (p['asin'], p['pin']) == (asin, pin)]
        if places:
            products[places[0]] = entry
        elif len(products) >= MAX_PRODUCTS:
            raise ProductError(f'You can track up to {MAX_PRODUCTS} products. Remove one first.')
        else:
            products.append(entry)
        write_json(folder / 'products.json', products)
    return asin


def remove_product(folder, asin, pin):
    with _changes:
        products = _read(folder / 'products.json', [])
        write_json(folder / 'products.json', [p for p in products if (p['asin'], p['pin']) != (asin, pin)])


def live_prices(folder):
    products = _read(folder / 'products.json', [])
    state, failures = _read(folder / 'state.json', {}), _read(folder / 'failures.json', {})
    history = {}
    path = folder / 'history.jsonl'
    if path.exists():
        for line in path.read_text(encoding='utf-8').splitlines():
            row = json.loads(line)
            history.setdefault(row['key'], []).append(
                {'checked_at': row['checked_at'], 'available': row['available'], 'price': row['price']})
    result = []
    for product in products:
        key = f"{product['asin']}:{product['pin']}"
        latest = state.get(key, {})
        result.append({'asin': product['asin'], 'pin': product['pin'], 'target': product['target'],
                       'name': latest.get('name'), 'available': latest.get('available'),
                       'price': latest.get('price'), 'checked_at': latest.get('checked_at'),
                       'failed_checks': failures.get(key, 0),
                       'history': history.get(key, [])[-HISTORY_SHOWN:][::-1]})
    return result


class SaveRequest(BaseModel):
    product: str = Field(min_length=1, max_length=2048)
    pin: str = Field(max_length=6)
    target: str | None = Field(default=None, max_length=20)


class RemoveRequest(BaseModel):
    asin: str = Field(max_length=10)
    pin: str = Field(max_length=6)


def own_page_only(request: Request):
    """There is no sign-in here, so refuse changes sent by any other website."""
    settings = request.app.state.browser_settings
    if (settings is None or request.headers.get('origin') != settings.origin
            or request.headers.get('sec-fetch-site', 'same-origin') != 'same-origin'
            or request.headers.get('content-type', '').split(';')[0].strip().lower() != 'application/json'):
        raise HTTPException(403, 'Browser request rejected.')


def live_prices_router(folder=FOLDER):
    router = APIRouter()

    @router.get('/api/live-prices')
    def read():
        try:
            return live_prices(folder)
        except (OSError, ValueError, KeyError, TypeError):
            raise HTTPException(503, 'The saved prices could not be read.') from None

    @router.post('/api/live-prices', dependencies=[Depends(own_page_only)])
    def save(body: SaveRequest):
        try:
            target = parse_target(body.target) if body.target and body.target.strip() else None
            save_product(folder, body.product, body.pin, target)
        except ProductError as error:
            raise HTTPException(400, str(error)) from None
        return read()

    @router.post('/api/live-prices/remove', dependencies=[Depends(own_page_only)])
    def remove(body: RemoveRequest):
        remove_product(folder, body.asin, body.pin)
        return read()
    return router
