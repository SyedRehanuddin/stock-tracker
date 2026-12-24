"""Email through Brevo's web address. Render's free plan blocks the usual mail ports, but not this."""
from html import escape

from .database.base import utc_now
from .tracker import limits
from .tracker.providers import CheckFailed, request_json

BREVO = 'https://api.brevo.com/v3/smtp/email'


class NoneLeft(CheckFailed):
    """A daily limit is reached. Nothing was sent."""


def ready(keys):
    return 'BREVO_API_KEY' in keys and 'MAIL_FROM' in keys


def page(content):
    return ('<html><body style="margin:0;padding:24px;font-family:Arial,sans-serif;font-size:16px;line-height:1.5;color:#111">'
            f'<div style="max-width:520px"><p style="font-weight:700">Stock Tracker</p>{content}</div></body></html>')


def button(words, address, colour='#111'):
    return (f'<p><a href="{escape(address)}" style="display:inline-block;padding:14px 22px;border-radius:10px;'
            f'background:{colour};color:#fff;font-weight:600;text-decoration:none">{escape(words)}</a></p>')


def post(session_scope, client, keys, to, subject, html, uses=()):
    """Send one finished email. `uses` are smaller daily limits, as (name, limit), that it counts against too."""
    day = f'{utc_now():%Y-%m-%d}'
    with session_scope() as session:  # Saved before sending, so a crash can never overspend.
        if not all(limits.take(session, f'{name}:{day}', limit) for name, limit in (*uses, ('mail', limits.MAILS_PER_DAY_ALL))):
            session.rollback()
            raise NoneLeft('Today\'s free emails are used up')
    request_json('Brevo', client, 'POST', BREVO, timeout=20, headers={'api-key': keys['BREVO_API_KEY']}, json={
        'sender': {'name': 'Stock Tracker', 'email': keys['MAIL_FROM']}, 'to': [{'email': to}],
        'subject': subject, 'htmlContent': page(html)})


def send(session_scope, client, keys, to, subject, lines, link=None, uses=()):
    """Send one email. `lines` are plain sentences; `link` is (words, address) and becomes a button."""
    parts = [f'<p>{escape(line)}</p>' for line in lines]
    if link:
        parts.insert(1, button(*link) + '<p style="font-size:14px">Button not working? Copy this address into your browser:'
                                        f'<br>{escape(link[1])}</p>')
    post(session_scope, client, keys, to, subject, ''.join(parts), uses)
