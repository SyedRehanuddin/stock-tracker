"""Check real Amazon.in prices with Clair and send Telegram alerts.

    python tools/price_watch.py add <ASIN or amazon.in link> --pin 700001 --target 4000
    python tools/price_watch.py chat-id        # after messaging your bot once
    python tools/price_watch.py test-message
    python tools/price_watch.py check          # one paid Clair request per product

Settings, products and the last seen prices live in .local-operations/price-watch/,
which Git ignores. Keys are read from settings.env there and are never printed.
"""
import argparse
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
import json
from pathlib import Path
import sys
from time import monotonic

import httpx2
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.app.live_prices import (  # noqa: E402
    FOLDER, ProductError, parse_target, save_product, write_json,
)
from backend.app.products.normalization import normalize_amazon_in_product  # noqa: E402
from backend.app.providers.amazon.mapping import clair_result  # noqa: E402
from backend.app.providers.amazon.transport import (  # noqa: E402
    CLAIR_ENDPOINT, HTTPLimits, HTTPResponse, TransportFailure, decode_response,
)
from backend.app.providers.models import (  # noqa: E402
    AmazonTrackingScope, Availability, OfferContext, TrackingMode,
)

SETTING_NAMES = ('CLAIR_API_KEY', 'TELEGRAM_BOT_TOKEN', 'TELEGRAM_CHAT_ID')
WARN_AFTER = 3  # failed checks in a row before one Telegram warning
LIMITS = HTTPLimits(connect_seconds=5, read_seconds=60, total_seconds=65)


class WatchError(Exception):
    """A message that is safe to show: never contains a key or a request URL."""


@dataclass(frozen=True)
class Seen:
    name: str
    available: bool
    price: Decimal | None


def read_json(path, default):
    return json.loads(path.read_text(encoding='utf-8')) if path.exists() else default


def load_settings(folder, *names):
    path = folder / 'settings.env'
    if not path.exists():
        folder.mkdir(parents=True, exist_ok=True)
        path.write_text(''.join(f'{name}=\n' for name in SETTING_NAMES), encoding='utf-8')
    values = dotenv_values(path, interpolate=False)
    missing = [name for name in names if not (values.get(name) or '').strip()]
    if missing:
        raise WatchError(f'Fill in {", ".join(missing)} in {path}')
    return {name: values[name].strip() for name in names}


def check_price(client, key, asin, pin):
    identity = normalize_amazon_in_product(asin).identity
    context = OfferContext(tracking=AmazonTrackingScope(TrackingMode.PIN_SPECIFIC, pin))
    started_at, clock = datetime.now(UTC), monotonic()
    try:
        response = client.get(CLAIR_ENDPOINT, params={'asin': asin, 'country': 'in', 'zip_code': pin},
                              headers={'Authorization': f'Bearer {key}', 'Accept': 'application/json'})
    except httpx2.HTTPError as error:
        raise WatchError(f'Clair could not be reached ({type(error).__name__})') from None
    if response.status_code != 200:
        reasons = {401: 'the Clair key was not accepted', 404: 'Amazon.in has no such product',
                   429: 'the Clair credit is used up or requests are too fast'}
        raise WatchError(reasons.get(response.status_code, f'Clair answered with error {response.status_code}'))
    received_at = datetime.now(UTC)
    try:
        payload = decode_response(HTTPResponse(response.content, status=200,
            content_type=response.headers.get('content-type', ''),
            elapsed_seconds=monotonic() - clock, received_at=received_at), limits=LIMITS)
    except TransportFailure as error:
        raise WatchError(f'Clair sent an unreadable answer ({error.code.value})') from None
    result = clair_result(payload, identity, context, started_at=started_at,
                          completed_at=received_at, received_at=received_at, limits=LIMITS)
    if result.availability == Availability.UNKNOWN:
        raise WatchError(f'the answer did not clearly show price and stock ({result.error.code.value})')
    return Seen(result.product_name, result.availability == Availability.AVAILABLE,
                result.price.amount if result.price else None)


def decide(previous, seen, target):
    """Return (alert reason or None, state to save once any alert has been delivered)."""
    previous = previous or {}
    was_available = previous.get('available')
    old_price = Decimal(previous['price']) if previous.get('price') else None
    alerted = Decimal(previous['alerted_price']) if previous.get('alerted_price') else None
    price = seen.price if seen.available else None
    at_target = target is not None and price is not None and price <= target
    reason = None
    if at_target and (alerted is None or price < alerted or was_available is False):
        reason = 'At or below your target price'
    elif seen.available and was_available is False:
        reason = 'Back in stock'
    elif target is None and price is not None and old_price is not None and price < old_price:
        reason = 'Price dropped'
    if at_target:
        alerted = price if reason else alerted
    elif price is not None:
        alerted = None
    return reason, {'available': seen.available,
                    # Keep the last known price while out of stock or unpriced.
                    'price': str(price) if price is not None else previous.get('price'),
                    'alerted_price': str(alerted) if alerted is not None else None}


def telegram(client, token, method, payload):
    try:
        response = client.post(f'https://api.telegram.org/bot{token}/{method}', json=payload)
        body = response.json()
    except (httpx2.HTTPError, ValueError) as error:
        # The request URL contains the token, so never show the original error.
        raise WatchError(f'Telegram could not be reached ({type(error).__name__})') from None
    if response.status_code != 200 or type(body) is not dict or body.get('ok') is not True:
        raise WatchError(f'Telegram refused the request (error {response.status_code})')
    return body['result']


def send_message(client, settings, text):
    telegram(client, settings['TELEGRAM_BOT_TOKEN'], 'sendMessage',
             {'chat_id': settings['TELEGRAM_CHAT_ID'], 'text': text})


def money(value):
    return 'no price shown' if value is None else f'₹{value:,.2f}'


def check_all(folder, client, settings, out=print):
    products = read_json(folder / 'products.json', [])
    if not products:
        raise WatchError('No products yet. Use the add command first.')
    state_path = folder / 'state.json'
    state, failures = read_json(state_path, {}), 0
    streak_path = folder / 'failures.json'
    streaks = read_json(streak_path, {})
    for product in products:
        asin, pin = product['asin'], product['pin']
        target = Decimal(product['target']) if product['target'] else None
        key = f'{asin}:{pin}'
        try:
            seen = check_price(client, settings['CLAIR_API_KEY'], asin, pin)
            reason, new_state = decide(state.get(key), seen, target)
            status = f'{"in stock" if seen.available else "out of stock"}, {money(seen.price)}'
            if reason:
                send_message(client, settings, f'{reason}\n{seen.name}\n{status}'
                             + (f'\nYour target: {money(target)}' if target else '')
                             + f'\nDelivery PIN: {pin}\nhttps://www.amazon.in/dp/{asin}')
            # Saved only after a needed alert was delivered, so a failed alert is tried again.
            checked_at = datetime.now(UTC).isoformat()
            state[key] = {**new_state, 'name': seen.name, 'checked_at': checked_at}
            write_json(state_path, state)
            with (folder / 'history.jsonl').open('a', encoding='utf-8') as history:
                history.write(json.dumps({'key': key, 'checked_at': checked_at, 'available': seen.available,
                                          'price': None if seen.price is None else str(seen.price)}) + '\n')
            streaks.pop(key, None)
            out(f'{asin}: {status}. ' + (f'Alert sent: {reason}.' if reason else 'No alert needed.'))
        except WatchError as error:
            failures += 1
            out(f'{asin}: FAILED, {error}.')
            streaks[key] = streaks.get(key, 0) + 1
            if streaks[key] == WARN_AFTER:
                try:
                    send_message(client, settings, f'Stock Tracker: the last {WARN_AFTER} checks of {asin} failed.\n'
                                 f'Latest reason: {error}.')
                except WatchError:
                    streaks[key] -= 1  # Try the warning again after the next failure.
        write_json(streak_path, streaks)
    return failures


def log_to(folder):
    def out(line):
        print(line)
        with (folder / 'checks.log').open('a', encoding='utf-8') as log:
            log.write(f'{datetime.now():%Y-%m-%d %H:%M} {line}\n')
    return out


def main(arguments=None, folder=FOLDER, client=None):
    parser = argparse.ArgumentParser(description='Real Amazon.in price checks with Telegram alerts')
    commands = parser.add_subparsers(dest='command', required=True)
    add = commands.add_parser('add', help='add a product, or change its target')
    add.add_argument('product')
    add.add_argument('--pin', required=True)
    add.add_argument('--target')
    commands.add_parser('check', help='check every product once')
    commands.add_parser('test-message', help='send a test message to Telegram')
    commands.add_parser('chat-id', help='show which chats have messaged your bot')
    options = parser.parse_args(arguments)
    # Retries cover failed connections only: a request that was sent is never repeated or paid twice.
    client = client or httpx2.Client(transport=httpx2.HTTPTransport(retries=2, trust_env=False),
                                     trust_env=False, follow_redirects=False,
                                     timeout=httpx2.Timeout(60, connect=5))
    try:
        with client:
            if options.command == 'add':
                target = parse_target(options.target) if options.target else None
                print(f'Watching {save_product(folder, options.product, options.pin, target)}.')
            elif options.command == 'chat-id':
                settings = load_settings(folder, 'TELEGRAM_BOT_TOKEN')
                updates = telegram(client, settings['TELEGRAM_BOT_TOKEN'], 'getUpdates', {})
                chats = {u['message']['chat']['id'] for u in updates if 'message' in u}
                print('\n'.join(f'TELEGRAM_CHAT_ID={chat}' for chat in sorted(chats))
                      or 'No messages yet. Send your bot any message in Telegram, then run this again.')
            elif options.command == 'test-message':
                send_message(client, load_settings(folder, 'TELEGRAM_BOT_TOKEN', 'TELEGRAM_CHAT_ID'),
                             'Stock Tracker test: alerts can reach you here.')
                print('Test message sent.')
            else:
                return 1 if check_all(folder, client, load_settings(folder, *SETTING_NAMES),
                                      log_to(folder)) else 0
        return 0
    except (WatchError, ProductError) as error:
        print(error)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
