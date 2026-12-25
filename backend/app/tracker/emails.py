"""Price alerts by email: the private links in them, and what they say.

A link's code holds the account and an end time, signed with the server's private key together with what
the link is for and the address it was sent to. So nothing about a link is stored, and one made to stop
emails cannot start them. The code sits after the # in the address, which browsers never send to a server.
"""
import base64
import hashlib
import hmac
from html import escape
import time
from uuid import UUID

from .. import mail
from . import cards, limits, shops

CONFIRM_HOURS = 24
GREEN = '#1d7a3e'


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
        ['Someone with a Stock Tracker account asked for price alerts at this address. If it was you, open this link:',
         f'It works for {CONFIRM_HOURS} hours.', 'If it wasn’t you, do nothing. No alerts will come.'],
        ('Yes, send me alerts', link), uses=(('alert-mail:all', limits.ALERT_MAILS_PER_DAY_ALL),))


def week(message, site, stop_code):
    """The weekly summary as a subject and the content."""
    count, products = cards.read_week(message)
    parts = [f'<p style="margin:0 0 18px;font-size:30px;line-height:1.2;font-weight:700">{cards.WEEK}</p>']
    for name, words in products:
        parts.append(f'<p style="margin:0 0 14px"><b>{escape(name)}</b><br>{escape(words)}</p>')
    parts.append(mail.button('Open my products', f'{site.origin}/#/products', GREEN))
    parts.append('<p style="margin-top:28px;font-size:13px;color:#555">You get this because you turned on the weekly summary. '
                 f'<a href="{site.origin}/#/settings">Change your alerts</a>, or <a href="{site.origin}/#/email/stop/{stop_code}">stop all alert emails</a>.</p>')
    return f'{cards.WEEK}: {count}', ''.join(parts)


def alert(message, watch, item, lowest, seller, site, stop_code, *, late=None):
    """Return the subject and the content. The words come from the saved alert, as in Telegram."""
    if message.startswith(cards.WEEK + '\n'):
        return week(message, site, stop_code)
    headline, name, found, link = cards.read_alert(message)
    if item is not None:
        name = cards.short_name(item.name, item.asin)
    price = next((amount for words, amount in found if words == 'Price'), None)
    subject = f'{headline.rstrip(".")}: {name}' + (f', {price}{cards.place_of(found, link)}' if price else '')
    rows = [*found, *([('Lowest seen', cards.inr(lowest))] if lowest is not None else []),
            *([(f'Sold by {seller}', None)] if seller and not any(words.startswith(cards.NOW_SOLD_BY) for words, _ in found) else []),
            *([(late, None)] if late else [])]
    parts = [f'<p style="margin:0;font-size:30px;line-height:1.2;font-weight:700">{escape(headline)}</p>',
             f'<p style="margin:6px 0 18px">{escape(name)}</p>']
    photo = cards.picture(item.image_url) if item is not None else None
    if photo:
        parts.append(f'<img src="{escape(photo)}" alt="" width="240" style="display:block;max-width:240px;height:auto;margin:0 0 18px">')
    for words, amount in rows:
        parts.append('<p style="margin:0 0 4px">' + (escape(words) if amount is None else f'{escape(words)}: <b>{amount}</b>'
                                                     if words == 'Price' else f'{escape(words)}: {amount}') + '</p>')
    if code := shops.code_in(link):
        parts.append(mail.button(f'Open on {shops.shop(code)}', link, GREEN))
    small = 'You get this because you turned on price alerts by email. '
    if watch is not None:
        small += f'<a href="{site.origin}/#/products/{watch.id}">See or pause this product</a>, or '
    small += f'<a href="{site.origin}/#/email/stop/{stop_code}">stop all alert emails</a>.'
    parts.append(f'<p style="margin-top:28px;font-size:13px;color:#555">{small}</p>')
    return ' '.join(subject.split()), ''.join(parts)
