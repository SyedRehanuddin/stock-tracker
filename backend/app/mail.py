"""Email through Brevo's web address. Render's free plan blocks the usual mail ports, but not this."""
from html import escape

from .database.base import utc_now
from .tracker import limits
from .tracker.chart import INK, TONES
from .tracker.providers import CheckFailed, request_json

BREVO = 'https://api.brevo.com/v3/smtp/email'
# Mail apps drop web fonts and style sheets. Everything is a table with its style on it, which even old Outlook can draw,
# and the big letters use a heavy font that the device has: Windows and Mac, then iPhone, then Android. Each is heavy by
# itself, so nothing may ask for bold: that smears them.
BIG = f"font-family:Impact,HelveticaNeue-CondensedBlack,sans-serif-black,'Arial Black',Arial,sans-serif;font-weight:400;color:{INK};line-height:1.08"
TABLE = 'role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"'


class NoneLeft(CheckFailed):
    """A daily limit is reached. Nothing was sent."""


def ready(keys):
    return 'BREVO_API_KEY' in keys and 'MAIL_FROM' in keys


def page(content, origin=''):
    """The website's black bar over the content. The logo is a file of the website, so it needs its address."""
    logo = f'<img src="{escape(origin)}/touch-icon.png" alt="" width="28" height="28" style="vertical-align:middle;border-radius:7px;margin-right:10px">' if origin else ''
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
            '<meta name="color-scheme" content="light"><meta name="supported-color-schemes" content="light"></head>'
            f'<body style="margin:0;padding:0;background:#fbf6ea"><table {TABLE} bgcolor="#fbf6ea"><tr><td align="center" style="padding:20px 12px 32px">'
            f'<table {TABLE} style="max-width:560px;font-family:Arial,sans-serif;font-size:16px;line-height:1.5;color:{INK};text-align:left">'
            f'<tr><td bgcolor="{INK}" style="padding:14px 28px;border-radius:14px 14px 0 0;color:#ffffff;font-size:18px;font-weight:700">{logo}'
            f'<span style="vertical-align:middle;letter-spacing:.035em">BuyYet</span></td></tr>{content}</table></td></tr></table></body></html>')


def card(tone, headline, words, parts, small=''):
    """The content of an email: a headline on the colour of the answer, as on the website, and the parts on white below it.
    headline and words are plain text; parts and small are HTML."""
    size = 46 if len(headline) < 18 else 34
    return (f'<tr><td bgcolor="{TONES[tone]}" style="padding:26px 28px 24px"><div style="{BIG};font-size:{size}px">{escape(headline)}</div>'
            + (f'<div style="margin-top:8px;font-size:18px;font-weight:700;line-height:1.35">{escape(words)}</div>' if words else '')
            + f'</td></tr><tr><td bgcolor="#ffffff" style="padding:24px 28px 28px;border-radius:0 0 14px 14px">{"".join(parts)}</td></tr>'
            + (f'<tr><td style="padding:18px 28px 0;font-size:13px;color:#5a5344">{small}</td></tr>' if small else ''))


def line(html, more=''):
    return f'<p style="margin:0 0 6px;{more}">{html}</p>'


def button(words, address):
    return (f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" style="margin:20px 0 0"><tr><td bgcolor="{INK}" style="border-radius:10px">'
            f'<a href="{escape(address)}" style="display:inline-block;padding:14px 24px;color:#ffffff;font-size:16px;font-weight:700;text-decoration:none">'
            f'{escape(words)}</a></td></tr></table>')


def post(session_scope, client, keys, to, subject, html, uses=(), origin=''):
    """Send one finished email. `uses` are smaller daily limits, as (name, limit), that it counts against too."""
    day = f'{utc_now():%Y-%m-%d}'
    with session_scope() as session:  # Saved before sending, so a crash can never overspend.
        if not all(limits.take(session, f'{name}:{day}', limit) for name, limit in (*uses, ('mail', limits.MAILS_PER_DAY_ALL))):
            session.rollback()
            raise NoneLeft('Today\'s free emails are used up')
    request_json('Brevo', client, 'POST', BREVO, timeout=20, headers={'api-key': keys['BREVO_API_KEY']}, json={
        'sender': {'name': 'BuyYet', 'email': keys['MAIL_FROM']}, 'to': [{'email': to}],
        'subject': subject, 'htmlContent': page(html, origin)})


def send(session_scope, client, keys, to, subject, lines, link=None, uses=(), origin='', tone='wait'):
    """Send one email about the account. `lines` are plain sentences; `link` is (words, address) and becomes a button under them."""
    parts, small = [f'<p style="margin:0 0 12px">{escape(words)}</p>' for words in lines], ''
    if link:
        parts.append(button(*link))
        small = f'Button not working? Copy this address into your browser:<br><span style="word-break:break-all">{escape(link[1])}</span>'
    post(session_scope, client, keys, to, subject, card(tone, subject.replace(' BuyYet', ''), '', parts, small), uses, origin)
