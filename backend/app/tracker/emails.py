"""Price alerts by email: the private links in them, and what they say.

A link's code holds the account and an end time, signed with the server's private key together with what
the link is for and the address it was sent to. So nothing about a link is stored, and one made to stop
emails cannot start them. The code sits after the # in the address, which browsers never send to a server.
"""
import base64
from decimal import Decimal
import hashlib
import hmac
from html import escape
import re
import time
from uuid import UUID

from .. import mail
from . import cards, limits, shops

CONFIRM_HOURS = 24


def _signature(key, action, start, email):
    return hmac.new(key, f'stocktracker/email-{action}/v1\0'.encode() + start + email.encode(), hashlib.sha256).digest()


def make_code(key, action, user_id, email, now=None):
    """action: confirm (ends after a day) or stop (0 means it never ends, because old emails stay around)."""
    ends = int(time.time() if now is None else now) + CONFIRM_HOURS * 3600 if action == 'confirm' else 0
    start = user_id.bytes + ends.to_bytes(8)
    return base64.urlsafe_b64encode(start + _signature(key, action, start, email)).decode().rstrip('=')


def read_code(code):
    """Return the account the code names and the raw code, or None. valid() must still check it."""
    try:
        raw = base64.b64decode(code + '=' * (-len(code) % 4), altchars=b'-_', validate=True)
    except ValueError:
        return None
    return (UUID(bytes=raw[:16]), raw) if len(raw) == 56 else None


def valid(key, action, raw, email, now=None):
    ends = int.from_bytes(raw[16:24])
    if (action == 'confirm') != (ends > 0) or (ends and ends <= (time.time() if now is None else now)):
        return False
    return hmac.compare_digest(raw[24:], _signature(key, action, raw[:24], email))


def uses(user_id):
    return (f'alert-mail:{user_id}', limits.ALERT_MAILS_PER_DAY), ('alert-mail:all', limits.ALERT_MAILS_PER_DAY_ALL)


def ask(scope, client, keys, site, user_id, email):
    """Ask whoever reads this address whether they want the alerts. Until they say yes, none are sent."""
    link = f'{site.origin}/#/email/confirm/{make_code(site.csrf_key, "confirm", user_id, email)}'
    mail.send(scope, client, keys, email, 'Do you want price alerts by email?',
        ['Someone with a BuyYet account asked for price alerts at this address. If it was you, press the button.',
         f'It works for {CONFIRM_HOURS} hours. If it wasn’t you, do nothing, and no alerts will come.'],
        ('Yes, send me alerts', link), uses=(('address-check:all', limits.ADDRESS_CHECKS_PER_DAY_ALL),), origin=site.origin)


def tone_of(headline, found):
    """The colour of the answer to "should I buy it?", as on the website. Without a target, a better price is good news."""
    worth = {words: Decimal(re.sub('[₹,]', '', amount)) for words, amount in found if amount}
    price, target = worth.get('Price'), worth.get('Your target')
    if headline == 'Buy it.' or headline == cards.CHEAPER or price is not None and target is not None and price <= target:
        return 'buy'
    if price is None or target is None:
        return 'none' if headline == 'New seller' else 'buy'
    return 'near' if (price - target) / price <= cards.NEAR else 'wait'


def week(message, site, stop_code):
    """The weekly summary as a subject and the content."""
    products, headline = cards.read_week(message)[1], cards.week_title(message)
    parts = [f'<p style="margin:0 0 14px;padding:0 0 14px;border-bottom:1px solid #dbd1bb"><b>{escape(name)}</b><br>{escape(words)}</p>' for name, words in products]
    parts.append(mail.button('Open my products', f'{site.origin}/#/products'))
    return headline, mail.card('buy' if any(cards.to_buy(words) for _, words in products) else 'none', headline, '', parts,
        f'You get this because you turned on the weekly summary. <a href="{site.origin}/#/settings" style="color:inherit">Change your alerts</a>, or '
        f'<a href="{site.origin}/#/email/stop/{stop_code}" style="color:inherit">stop all alert emails</a>.')


def alert(message, watch, item, lowest, seller, site, stop_code, *, late=None):
    """Return the subject and the content. The words come from the saved alert, as in Telegram."""
    if message.startswith(cards.WEEK + '\n'):
        return week(message, site, stop_code)
    headline, name, found, link = cards.read_alert(message)
    if item is not None:
        name = cards.short_name(item.name, item.asin)
    price = next((amount for words, amount in found if words == 'Price'), None)
    subject = f'{headline.rstrip(".")}: {name}' + (f', {price}{cards.place_of(found, link)}' if price else '')
    parts = []
    photo = cards.picture(item.image_url) if item is not None else None
    if photo:
        parts.append(f'<img src="{escape(photo)}" alt="" width="504" style="display:block;width:100%;max-width:504px;height:auto;margin:0 0 20px">')
    if price:
        parts.append(mail.line(f'Price: <b>{price}</b>{cards.place_of(found, link)}', 'font-size:24px;line-height:1.3'))
    parts += [mail.line(escape(row)) for row in [*cards.alert_lines(headline, found, lowest, seller), *([late] if late else [])]]
    if code := shops.code_in(link):
        parts.append(mail.button(f'Open on {shops.shop(code)}', link))
    small = 'You get this because you turned on price alerts by email. '
    if watch is not None:
        small += f'<a href="{site.origin}/#/products/{watch.id}" style="color:inherit">See or pause this product</a>, or '
    small += f'<a href="{site.origin}/#/email/stop/{stop_code}" style="color:inherit">{"stop" if watch is not None else "Stop"} all alert emails</a>.'
    return ' '.join(subject.split()), mail.card(tone_of(headline, found), headline, name, parts, small)
