"""What the bot says: words and buttons only. Nothing here reads the database or the internet.

A button's data is `verb:product[:value]` and at most 64 bytes. A `+` in front asks for the answer in
a new message, so an alert stays in the chat as it was sent.
"""
from decimal import ROUND_FLOOR, Decimal, InvalidOperation
from html import escape
import re

from . import limits
from .details import photo as known_photo
from .insight import INDIA
from .shops import code_in, shop, url as shop_url
from .telegram import Card

NEAR, LOWER = Decimal('.05'), Decimal('.9')
WEEK, NOW_SOLD_BY = 'Your week', 'Now sold by'  # How a weekly summary and a line about a new seller begin.
BUTTON = 32  # Letters that fit on a button as wide as the message, on a phone
DOTS = {'buy': '🟢', 'near': '🟠', 'wait': '🟡', 'none': '⚪'}
ELSEWHERE = 'On '  # How the line about the other shop begins: On Amazon: ₹4,599.
CHEAPER = 'Cheaper than you paid'  # The one alert about a product that was bought, not watched.
HEADLINES = {'At or below your target price': 'Buy it.', 'Back in stock': 'Back in stock.', 'Price dropped': 'The price dropped.'}


def inr(value):
    """150000 is ₹1,50,000 and 4599.5 is ₹4,599.50."""
    whole, _, part = f'{Decimal(value):.2f}'.partition('.')
    head, tail = whole[:-3], whole[-3:]
    head = re.sub(r'(?<=\d)(?=(?:\d\d)+$)', ',', head)
    return '₹' + (head + ',' if head else '') + tail + ('' if part == '00' else '.' + part)


def moment(at):
    at = at.astimezone(INDIA)
    return f'{at.day} {at:%b}, {at.hour % 12 or 12}:{at:%M} {"AM" if at.hour < 12 else "PM"}'


def date(at):
    at = at.astimezone(INDIA)
    return f'{at.day} {at:%b}'


def short_name(name, asin):
    """Amazon names carry the whole specification. Keep the part people say out loud, like the website."""
    if not name:
        return f'{shop(asin)} product {asin}'
    first = re.split(r'\s*[|(,;]|\s[-–—:]\s|\swith\s', name, flags=re.I)[0].strip() or name
    short = first if len(first) <= 44 else re.sub(r'\s+\S*$', '', first[:45])
    short = re.sub(r'(?:\s+(?:in|for|and|of|the|by|to|from|&|-))+$', '', short, flags=re.I)
    # Two colours of one product have the same first words. The colour stands in brackets at the end.
    kind = re.search(r'\(([A-Z][a-z]+(?: [A-Z][a-z]+){0,2})\)$', name.strip())
    return f'{short}, {kind[1]}' if kind and len(kind[1]) <= 20 and kind[1] not in short else short


def brief(p):
    """The name on a button. A phone cuts longer ones, and then the colour is lost."""
    name = short_name(p.name, p.asin)
    if len(name) <= BUTTON:
        return name
    first, comma, kind = name.partition(', ')
    return re.sub(r'\s+\S*$', '', first[:BUTTON - len(comma + kind)]) + '…' + comma + kind


def picture(address):
    if not address or not known_photo(address):
        return None
    return re.sub(r'(?:\._[^/]*_)?(\.(?:jpg|jpeg|png|webp))$', r'._SL800_\1', address, flags=re.I)  # Not the huge original.


def answer(product):
    """The website's answer to "should I buy it today?": its colour, its words, and why."""
    if product.checked_at is None:
        return ('none', 'No price yet.', 'I try again by myself.') if product.failed_checks else ('none', 'Checking.', 'The first price arrives with the next check.')
    if product.available is False or product.price is None:
        return 'none', 'Sold out.', ('' if product.paused else 'You get a message when one of the shops has it again.' if product.shops
                                     else 'You get a message when it is back in stock.')
    if product.target is None:
        return 'none', 'Your call.', 'Set a target and I’ll answer for you.'
    gap = product.price - product.target
    if gap <= 0:
        return 'buy', 'Buy it.', 'It is exactly at your target.' if gap == 0 else f'It is {inr(-gap)} below your target.'
    near = gap / product.price <= NEAR
    return 'near' if near else 'wait', 'Almost.' if near else 'Not yet.', f'It is {inr(gap)} above your target.'


def closeness(product):
    """For sorting, as on the website: closest to buying first, then those without a target, then those without a price."""
    if product.price is None or product.available is False:
        return 3
    return 2 if product.target is None else min(1, (product.price - product.target) / product.price)


def good_price(product, found):
    """One line from our own saved prices, or None when there is nothing useful to say."""
    if found.kind in ('early', 'none') or found.usual is None or product.price is None:
        return None
    if found.kind == 'usual':
        return f'Usual price: {inr(found.usual)}, ' + ('the same' if found.usual == product.price else 'about the same')
    apart = max(1, round(abs(1 - product.price / found.usual) * 100))
    return f'Usual price: {inr(found.usual)}, so this is {apart}% {"more" if found.kind == "high" else "less"}'


def at_shop(p):
    """Where the price is, when there are two shops."""
    return f' at {shop(p.asin)}' if p.shops else ''


def other_shop(p):
    """One line about the shop that is not the better one, or None."""
    other = next((one for one in p.shops if one.asin != p.asin), None)
    if other is None:
        return None
    place = ELSEWHERE + shop(other.asin)
    if not other.available or other.price is None:
        return f'{place}: ' + ('not checked yet' if other.checked_at is None else 'sold out' if p.available else 'sold out too')
    if not other.fresh:
        return f'{place}: {inr(other.price)} on {date(other.checked_at)}, too old to compare'
    if not p.available or p.price is None or other.price == p.price:
        return f'{place}: {inr(other.price)}' + (', the same price' if other.price == p.price else '')
    return f'{place}: {inr(other.price)}, {inr(other.price - p.price)} more'


def button(words, data=None, *, url=None, style=None):
    return {'text': words, **({'url': url} if url else {'callback_data': data}), **({'style': style} if style else {})}


def key(product):
    return product.id.hex


def title(product):
    return escape(short_name(product.name, product.asin))


def shop_price(value):
    """A round amount at or below this one."""
    step = 1 if value < 200 else 10 if value < 10_000 else 100
    return (value / step).to_integral_value(ROUND_FLOOR) * step


def worth_waiting_for(p, found):
    """The website's suggested target and why, or None when there is none or it is the target already."""
    good = found and found.good_price
    if not good or good.target is None or good.target == p.target:
        return None
    return good.target, f'It cost {inr(good.target)} or less on {good.target_days} of {good.days} days, so that is worth waiting for.'


def offers(p, found, less):
    """Targets to pick with one press: the suggested one, and round amounts some percent below today's price."""
    fair, id = worth_waiting_for(p, found), key(p)
    rows = [[button(f'{inr(fair[0])}, worth waiting for', f't:{id}:{fair[0]:f}')]] if fair else []
    known = {p.target, Decimal(0)}
    good = found and found.good_price
    floor = good.lowest * LOWER if good and good.usual is not None else 0  # Far below every price it had: not worth offering.
    amounts = {shop_price(p.price * (100 - off) / 100): off for off in reversed(less)} if p.price is not None else {}
    return rows, [button(f'{inr(amount)}, {off}% less', f't:{id}:{amount:f}') for amount, off in reversed(amounts.items())
                  if amount not in known and amount >= floor and not (fair and abs(amount - fair[0]) < fair[0] / 50)]  # Too much like the suggested one.


def together(*groups):
    """Groups of lines with an empty line between them. Empty groups leave no gap."""
    return '\n\n'.join('\n'.join(lines) for lines in groups if lines)


def shop_buttons(p, style=None):
    """The better shop first and in colour."""
    return [button(f'Open on {shop(p.asin)}', url=p.url, style=style),
            *(button(f'Open on {shop(one.asin)}', url=one.url) for one in p.shops if one.asin != p.asin)]


def first_check(p):
    """While a product nobody has checked yet gets its first price."""
    return Card(f'<b>Got it.</b> I’m checking the price on {shop(p.asin)}. This can take a minute.', [[button('‹ All products', 'l')]])


def checking(p):
    return f'Checking the price on {" and ".join(map(shop, codes(p)))}. This can take a minute.'


def product(p, found=None, note=None):
    """found: the website's Details, for the good-price answer. note: what just happened, said first."""
    tone, words, why = answer(p)
    choosing = p.target is None and p.price is not None and p.available  # Then one press sets the target.
    facts = []
    if p.price is not None:
        facts.append(f'{"Price" if p.available else "Last price"}: <b>{inr(p.price)}</b>{at_shop(p)}')
    if other := other_shop(p):
        facts.append(other)
    if p.target is not None:
        facts.append(f'Your target: {inr(p.target)}')
    if found is not None and (verdict := good_price(p, found.good_price)):
        facts.append(verdict)
    if p.lowest is not None and p.lowest != p.highest:
        facts.append('This is the lowest price so far' if p.available and p.price is not None and p.price <= p.lowest else f'Lowest so far: {inr(p.lowest)}')
    lines = [together([f'<i>{escape(note)}</i>'] if note else [], [f'<b>{title(p)}</b>'],
        [f'{DOTS[tone]} <b>{words}</b> {"" if choosing else why}'.rstrip()], facts,
        [f'<i>Checked {moment(p.checked_at)}{". The last try didn’t work" if p.failed_checks else ""}.</i>'] if p.checked_at is not None else [],
        ['🔕 Messages about this product are paused.'] if p.paused else [])]
    id, rows = key(p), []
    if choosing:
        first, others = offers(p, found, (5, 10))
        if first:
            lines += ['', worth_waiting_for(p, found)[1]]
        lines += ['', '<b>What do you want to pay?</b>']
        rows = [[one | {'style': 'primary'} for one in row] for row in (*first, others)]
    change = button('Change target' if p.target is not None else 'Another target' if rows else 'Set a target', f't:{id}')
    if p.paused:
        rows.append([button('Start messages again', f's:{id}:0')])
    rows += [shop_buttons(p, 'success' if tone == 'buy' else None if choosing else 'primary'),
             [change, *([button('Price chart', f'g:{id}')] if p.price is not None else [])],
             [button('Check now', f'c:{id}'), *([button('I bought it', f'b:{id}')] if p.price is not None else [])],
             [button('‹ All products', 'l'), button('More', f'o:{id}')]]
    return Card('\n'.join(lines).rstrip(), [row for row in rows if row], picture(p.image_url))


def codes(p):
    return [one.asin for one in p.shops] or [p.asin]


def more(p, site, found=None):
    """What is needed once in a while, so that the product itself stays short."""
    id, about = key(p), []
    if found is not None and found.seller:
        about.append(f'Sold by {escape(found.seller)}' + (f' at {shop(found.source)}' if p.shops and found.source else ''))
    if p.rating is not None:
        about.append(f'Rated {p.rating} out of 5')
    other = 'Flipkart' if shop(p.asin) == 'Amazon' else 'Amazon'
    text = together([f'<b>{title(p)}</b>'], about, [f'Messages: {"paused" if p.paused else "on"}', f'PIN code: {p.pin or "none"}'],
        ['To follow only one of the shops, open it on the website.' if p.shops
         else f'Is it cheaper on {other}? Add that link on the website, and I watch both prices.'])
    return Card(text, [[button('See it on the website', url=f'{site}/#/products/{p.id}')],
        [button('Start messages', f's:{id}:0') if p.paused else button('Pause messages', f's:{id}:1'), button('Change PIN code' if p.pin else 'Add a PIN code', f'z:{id}')],
        [button('‹ Back', f'p:{id}'), button('Stop watching', f'r:{id}')]], picture(p.image_url))


def checked(before, after):
    """What a check the person asked for has found."""
    if before.checked_at is None:
        return 'From now on I check it by myself, two to four times a day.'
    if not after.available:
        return 'It sold out since the last check.' if before.available else 'It is still sold out.'
    if not before.available or before.price is None:
        return 'It is back in stock.'
    gap = after.price - before.price
    return 'The price is still the same.' if gap == 0 else f'{inr(abs(gap))} {"less" if gap < 0 else "more"} than at the last check.'


def in_list(p):
    """One product in a line: the answer, the price, and how far it is from the target."""
    words = answer(p)[1]
    if p.checked_at is None:
        return words
    if p.available is False or p.price is None:
        return words + (f' It was {inr(p.price)}.' if p.price is not None else '')
    if p.target is None:
        return f'{words} <b>{inr(p.price)}</b>{at_shop(p)}, no target yet'
    gap = p.price - p.target
    return f'{words} <b>{inr(p.price)}</b>{at_shop(p)}, ' + ('exactly your target' if gap == 0 else f'{inr(abs(gap))} {"above" if gap > 0 else "below"} your target')


def products(items, capacity, site, news=None):
    """news: something that just happened, said above the list."""
    top = [f'<b>{escape(news)}</b>', ''] if news else []
    if not items:
        return Card('\n'.join([*top, '<b>Start with one thing you want to buy.</b>', '', 'Send me its link from Amazon.in or Flipkart. '
            'I check the price, you pick what you want to pay, and I message you when it gets there.']),
            [[button('How do I get the link?', 'a')], [button('Open the website', url=site + '/#/products')]])
    tones = [answer(p)[0] for p in items]
    buy = tones.count('buy')
    head = (('One' if buy == 1 else str(buy)) + ' to buy today.' if buy else 'Nearly there.' if 'near' in tones
            else 'Nothing to buy today.' if 'wait' in tones else 'Your products.')
    lines = [*top, f'<b>{head}</b>']
    for p, tone in zip(items, tones):
        lines += ['', f'{DOTS[tone]} {title(p)}{" 🔕" if p.paused else ""}', in_list(p)]
    last = [button('Open the website', url=site + '/#/products')]
    if len(items) < capacity:
        last.insert(0, button('Add a product', 'a'))
    else:
        lines += ['', f'<i>All {capacity} places are used.</i>']
    return Card('\n'.join(lines), [*([button(f'{DOTS[tone]} {brief(p)}', f'p:{key(p)}')] for p, tone in zip(items, tones)), last])


def help_card(site):
    return Card('<b>How it works</b>\n\n1. Send me a product link from Amazon.in or Flipkart.\n2. Pick the price you want to pay.\n'
        '3. I check it two to four times a day, and message you when it gets there.\n\n<b>Shortcuts</b>\n'
        'Send a price, such as 3999, to change a target.\nSend a part of a product’s name to open it.\n'
        'The Menu button next to the message box has every command.\n\n<b>Amazon or Flipkart?</b>\nOn the website you can add both links of one product. Then I tell you where it is cheaper.\n\n'
        'This is the same account as the website, so a change in one place shows in both.',
        [[button('My products', 'l', style='primary')], [button('Add a product', 'a'), button('What you bought', 'h')],
         [button('Choose messages', 'e'), button('Open the website', url=site)]])


def how_to_add():
    return Card('<b>Send me the product’s link.</b>\n\n<b>From the Amazon app:</b> open the product, press Share, and pick this chat in Telegram.\n'
                '<b>From Flipkart:</b> open the product in your browser, copy the address, and paste it here.\n\nThen I check the price, and you pick what you want to pay.',
                [[button('‹ My products', 'l')]])


def full(capacity):
    return Card(f'<b>All {capacity} places are used.</b>\n\nOpen a product you no longer need. Press <b>I bought it</b>, or <b>More</b> and then <b>Stop watching</b>. That frees its place.',
                [[button('‹ All products', 'l')]])


def unknown(words, link=False):
    """link: what went wrong was about a product's link."""
    return Card(escape(words), [*([[button('How do I get the link?', 'a')]] if link else []), [button('My products', 'l'), button('How it works', 'i')]])


def old_link(site):
    return Card('<b>That link no longer works.</b>\n\nOpen Settings on the website and press <b>Connect Telegram</b> to get a new one.',
                [[button('Open Settings', url=site + '/#/settings', style='primary')]])


def kept():
    return Card('Nothing was changed.', [[button('My products', 'l')]])


def connect(site):
    return Card('<b>I watch prices and tell you when to buy.</b>\n\nYou send me a product from Amazon.in or Flipkart and pick the price you want to pay. '
                'I message you when it gets there.\n\nFirst I need to know which account is yours:\n1. Create a free account on the website, or sign in.\n'
                '2. Open Settings there and press <b>Connect Telegram</b>.\n3. Open the link or scan the code it shows. It brings you back here.',
                [[button('Create a free account', url=site + '/#/register', style='primary')], [button('I have an account', url=site + '/#/settings')]])


def switch(code):
    return Card('This chat is already connected to another Stock Tracker account.\n\nMove it to the account that made this link? '
        'Only say yes if you made the link yourself. The other account then gets no more messages here.',
        [[button('Move it', f'k:{code}', style='danger'), button('Keep it as it is', 'n')]])


def pick(question, items, verb, value=''):
    """Which product? The same question for every command."""
    return Card(escape(question), [*([button(brief(p), f'{verb}:{key(p)}{value}')] for p in items),
                                   [button('‹ All products', 'l')]])


def mute(items):
    """Every product with its messages on or off. A press changes it."""
    rows = [[button(f'{"🔕" if p.paused else "🔔"} {brief(p)}', f'm:{key(p)}:{int(not p.paused)}')] for p in items]
    if len(items) > 1:
        off = sum(p.paused for p in items)
        rows.append([*([button('Pause all', 'm:all:1')] if off < len(items) else []), *([button('Start all', 'm:all:0')] if off else [])])
    return Card('<b>Messages for each product</b>\n\nPress a product to pause its messages 🔕 or start them again 🔔. I still check and save the price of a paused one.',
                [*rows, [button('‹ All products', 'l'), button('Choose messages', 'e')]])


def target(p, found=None):
    fair = worth_waiting_for(p, found)
    lines = [f'<b>{title(p)}</b>', '', '<b>What do you want to pay?</b> I message you when the price is there or lower.', '']
    lines.append(f'{"Price" if p.available else "Last price"}: <b>{inr(p.price)}</b>{at_shop(p)}' if p.price is not None else 'There is no price yet.')
    lines.append(f'Your target: {inr(p.target)}' if p.target is not None else 'You have no target, so I tell you about every drop.')
    if p.shops:
        lines.append('One target counts for both shops.')
    if fair:
        lines += ['', fair[1]]
    id, (rows, others) = key(p), offers(p, found, (5, 10, 20))
    others.append(button('Type a price', f'y:{id}'))
    rows += [others[at:at + 2] for at in range(0, len(others), 2)]
    last = [button('‹ Back', f'p:{id}'), *([button('Remove the target', f't:{id}:0')] if p.target is not None else [])]
    return Card('\n'.join(lines), [*rows, last], picture(p.image_url))


def pin_rule(pin):
    """Small drops and the messages people turn on themselves use the general price, see checker.py."""
    return f'When it reaches your target or is back in stock, I check the price for {pin} before I message you. If I can’t, the message says so.'


def pin(p):
    """Only for a product that has one. Without one the question itself says what it is for."""
    return Card(f'<b>{title(p)}</b>\n\n{pin_rule(p.pin)}',
                [[button('Change PIN code', f'x:{key(p)}')], [button('Remove PIN code', f'z:{key(p)}:0')], [button('‹ Back', f'o:{key(p)}')]], picture(p.image_url))


def bought(p):
    rows, id = [], key(p)
    if p.shops:  # Which shop decides whose price is followed from now on.
        for one, paid, another in zip(p.shops, 'bf', 'wq'):
            rows.append([*([button(f'{inr(one.price)} at {shop(one.asin)}', f'{paid}:{id}:{one.price:f}', style='success')] if one.price is not None else []),
                         button(f'Other, {shop(one.asin)}', f'{another}:{id}')])
    elif p.price is not None:
        rows.append([button(f'{inr(p.price)}, {"today’s price" if p.available else "the last price"}', f'b:{id}:{p.price:f}', style='success')])
    return Card(f'<b>What did you pay for the {title(p)}?</b>\n\n' + ('Pick the shop. Press “Other” to type another amount.\n\n' if p.shops else '') + f'I keep the price, take the product off your list, '
                f'and tell you if it gets clearly cheaper in the next {limits.FOLLOW_BOUGHT_DAYS} days.',
                [*rows, *([] if p.shops else [[button('Another amount', f'w:{id}')]]), [button('‹ Back', f'p:{id}')]], picture(p.image_url))


def day(at):
    return f'{at.astimezone(INDIA):%d %B}'.lstrip('0')


def on_the_day(b):
    """How good the price was on the day it was bought, in the website's words."""
    if b.usual is not None:
        gap = b.usual - b.paid
        return 'Its usual price' if gap == 0 else f'{inr(abs(gap))} {"less" if gap > 0 else "more"} than its usual price'
    if b.highest is not None and b.highest > b.lowest and b.paid < b.highest:
        return f'{inr(b.highest - b.paid)} below the highest price I saw'
    return None


def was_bought(b, site, two=False):
    """two: it was watched at two shops, so the shop is worth a word."""
    good = on_the_day(b)
    lines = [f'<b>Saved. You paid {inr(b.paid)}{" at " + shop(b.asin) if two else ""}.</b>', title(b), '', *([good + '.'] if good else []), 'It is off your list.']
    if b.follow_until is not None:
        lines.append(f'I’ll tell you if it gets clearly cheaper before {day(b.follow_until)}, in case you can still return it.')
    return Card('\n'.join(lines), [[button('‹ All products', 'l'), button('What you bought', 'h')],
                                   [button('Correct it on the website', url=site + '/#/bought')]], picture(b.image_url))


def purchases(found, site):
    links = [[button('‹ All products', 'l'), button('Open the website', url=site + '/#/bought')]]
    if not found:
        return Card('<b>Nothing bought yet.</b>\n\nWhen you buy something you are watching, open it here and press <b>I bought it</b>. Then you see how good the price was.', links)
    saved = sum((b.usual - b.paid for b in found if b.usual is not None), Decimal(0))
    lines = [f'<b>You saved {inr(saved)}.</b>' if saved > 0 else '<b>What you bought</b>']
    if saved > 0:
        lines.append('Compared with the usual prices, from my own checks.')
    for b in found[:PURCHASES]:
        good = on_the_day(b)
        lines += ['', f'<b>{title(b)}</b>', f'{inr(b.paid)} on {day(b.bought_at)}' + (f', {good[0].lower()}{good[1:]}' if good else '')]
        if b.price is not None and b.available and b.price != b.paid:
            lines.append(f'At my last check: {inr(b.price)}, {inr(abs(b.price - b.paid))} {"more" if b.price > b.paid else "less"}')
    if len(found) > PURCHASES:
        lines += ['', f'<i>The other {len(found) - PURCHASES} are on the website.</i>']
    return Card('\n'.join(lines), links)


QUESTIONS = {'target': ('What price do you want to pay for the {}?', 'Such as 3999'), 'paid': ('What did you pay for the {}?', 'Such as 3999'),
             'pin': ('What is your PIN code? Prices can differ between cities, so I check the {} there before I tell you to buy.', 'Six digits')}


def ask(p, what, wrong=None, code=None):
    """The answer comes back as a reply to this message, and the link in it says which product and what was asked.
    code: which of its two shops it is about."""
    words, hint = QUESTIONS[what]
    return Card((f'{escape(wrong)}\n\n' if wrong else '') + words.format(f'<a href="{escape(shop_url(code) if code else p.url)}#{what}">{title(p)}</a>' + (f' at {shop(code)}' if code and p.shops else '')), ask=hint)


def asked(message):
    """Read the product and the question back from such a message."""
    for entity in (message or {}).get('entities') or []:
        address, _, what = (entity.get('url') or '').partition('#')
        code = code_in(address)
        if code and what in QUESTIONS and address == shop_url(code):
            return code, what
    return None


def remove(p):
    return Card(f'<b>Stop watching the {title(p)}?</b>\n\nYou get no more messages about it. If you add it again later, its saved prices are still there.',
                [[button('Yes, stop', f'r:{key(p)}:1', style='danger'), button('Keep it', f'p:{key(p)}')]], picture(p.image_url))


def chart(p, png, found=None):
    tone, _, why = answer(p)
    verdict = found and good_price(p, found.good_price)
    return Card('\n'.join(filter(None, (f'<b>{title(p)}</b>', why, verdict))),  # The picture says the rest.
                [shop_buttons(p, 'success' if tone == 'buy' else 'primary'), [button('‹ Back', f'p:{key(p)}'), button('Change target' if p.target is not None else 'Set a target', f't:{key(p)}')]], png)


def place_of(found, link):
    """` at Flipkart` when an alert is about a product at two shops."""
    code = code_in(link)
    return f' at {shop(code)}' if code and any(re.match(f'{ELSEWHERE}(Amazon|Flipkart)\\b', words) for words, _ in found) else ''


def read_alert(message):
    """A saved alert as its headline, the full product name, (words, amount or None) for each line, and the link."""
    reason, *rest = message.split('\n')
    lines = []
    for line in rest[1:-1]:
        words, _, amount = line.partition(': ')
        try:
            lines.append((words, inr(Decimal(re.sub('[₹,]', '', amount)))))
        except InvalidOperation:
            lines.append((re.sub(r'₹[\d,]+\.\d\d', lambda found: inr(Decimal(re.sub('[₹,]', '', found[0]))), line), None))
    return HEADLINES.get(reason, reason), rest[0] if rest else '', lines, rest[-1] if rest else ''


CHOICES = (('lowest', 'Lowest price so far'), ('big_drop', 'Drop of 10% or more'), ('new_seller', 'New seller'),
           ('weekly', 'Weekly summary'))
PURCHASES = 10  # In one message. The website has them all.
QUIET = 22, 7  # What the button in the chat sets. The website has every hour.


def hour(value):
    return f'{value % 12 or 12} {"AM" if value < 12 else "PM"}'


def choices(mine):
    """mine: the website's Choices."""
    rows = [[button(('✅ ' if getattr(mine, name) else '⬜ ') + words, f'e:{name}:{int(not getattr(mine, name))}')] for name, words in CHOICES]
    quiet = mine.quiet_from is not None
    start, end = (mine.quiet_from, mine.quiet_until) if quiet else QUIET
    rows.append([button(f'{"✅" if quiet else "⬜"} Quiet from {hour(start)} to {hour(end)}', f'e:quiet:{int(not quiet)}')])
    return Card('<b>What should I tell you about?</b>\n\nAlways: it reaches your target, or is back in stock. Without a target, every drop too.\n\n'
        'Turn on more, for all your products, here and by email:\n'
        '<b>Lowest price so far</b>: after 7 days of checks\n<b>Drop of 10% or more</b>: compared with the last 7 days\n'
        '<b>New seller</b>: one I haven’t seen on it before\n<b>Weekly summary</b>: on Sunday after 10 AM\n'
        '<b>Quiet hours</b>: messages wait until they end. You can set other hours on the website\n\n'
        '<i>The first three use the general price, not the one for your PIN code.</i>',
        [*rows, [button('‹ All products', 'l'), button('Pause one product', 'm')]])


def alert_lines(headline, found, lowest, seller):
    """What a message says under its headline and the price, the same words in Telegram and by email."""
    worth = {words: Decimal(re.sub('[₹,]', '', amount)) for words, amount in found if amount}
    price, lines = worth.get('Price'), []
    for words, amount in sorted(found, key=lambda line: line[0] != 'Your target'):  # The target decides, so it is first.
        if words == 'Price':
            continue
        gap = price - worth[words] if price is not None and amount else None
        if words == 'Your target' and gap is not None:
            lines.append(f'Exactly at your target of {amount}' if gap == 0 else f'{inr(abs(gap))} {"above" if gap > 0 else "below"} your target of {amount}')
        elif words == 'You paid' and gap is not None and gap < 0:
            lines.append(f'{inr(-gap)} less than the {amount} you paid')
        elif words.startswith(ELSEWHERE) and gap is not None and gap <= 0:
            lines.append(f'{words}: {amount}, ' + (f'{inr(-gap)} more' if gap else 'the same price'))
        else:
            lines.append(words if amount is None else f'{words}: {amount}')
    if lowest is not None and not headline.startswith(('Lowest', CHEAPER)):
        lines.append('This is the lowest price so far' if price is not None and price <= lowest else f'Lowest so far: {inr(lowest)}')
    if seller and not any(words.startswith(NOW_SOLD_BY) for words, _ in found):
        lines.append(f'Sold by {seller}')
    return lines


def read_week(message):
    """A saved weekly summary as its second line and (product, what it did) for each product."""
    head, *parts = message.split('\n\n')
    return head.partition('\n')[2], [part.partition('\n')[::2] for part in parts]


def to_buy(words):
    """Whether a product in the weekly summary is at its target."""
    return 'At your target.' in words or 'below your target.' in words


def week_title(message):
    size, parts = read_week(message)
    told = [words for _, words in parts]
    count = sum(map(to_buy, told))
    return WEEK + (f': {"one" if count == 1 else count} to buy' if count else ': nothing to buy yet' if any('your target' in words for words in told) else f': {size}')


def week(message, site):
    lines = [f'<b>{week_title(message)}</b>']
    for name, words in read_week(message)[1]:
        lines += ['', ('🟢 ' if to_buy(words) else '') + f'<b>{escape(name)}</b>', escape(words)]
    return Card('\n'.join(lines), [[button('My products', '+l', style='primary'), *([button('Open the website', url=site + '/#/products')] if site else [])],
                                   [button('Choose your messages', '+e')]])


def alert(message, watch, item, lowest, seller, *, late=None, site=None):
    """The saved alert text, dressed up. Its own words are used, because the price in it was the one confirmed.
    watch is None when the product was bought, or removed since. item is None when nothing is known about it."""
    if message.startswith(WEEK + '\n'):
        return week(message, site)
    headline, name, found, link = read_alert(message)
    code = code_in(link)
    if code is None:
        return Card(escape(message + (f'\n{late}' if late else '')), [[button('Open', url=link)]] if link.startswith('https://') else [])
    place = f'Open on {shop(code)}'
    # The first line is all that a phone shows on its locked screen, so the price is in it.
    amounts = dict(found)
    price, target = amounts.get('Price'), amounts.get('Your target')
    ready = headline == 'Buy it.' or bool(price and target and Decimal(re.sub('[₹,]', '', price)) <= Decimal(re.sub('[₹,]', '', target)))
    told = alert_lines(headline, found, lowest, seller)
    if headline == 'New seller' and price:  # There the seller is the news, not the price.
        told.insert(0, f'Price: {price}{place_of(found, link)}')
    elif price:
        headline = headline.rstrip('.') + ': ' + price + place_of(found, link)
    name = short_name(item.name if item is not None else name, code)
    lines = [('🟢 ' if ready else '') + f'<b>{escape(headline)}</b>', escape(name), '', *map(escape, told)]
    if late:
        lines += ['', f'<i>{late}</i>']
    rows = [[button(place, url=link, style='success' if ready else 'primary')]]
    if watch is None or item is None:
        rows.append([button('What you bought', '+h') if message.startswith(CHEAPER + '\n') else button('My products', '+l')])
    else:
        id = watch.id.hex
        rows += [[button('I bought it', f'+b:{id}'), button('Price chart', f'+g:{id}')],
                 [button('Change target' if target else 'Set a target', f'+t:{id}'), button('Pause messages', f'+s:{id}:1')]]
    return Card('\n'.join(lines), rows, picture(item.image_url) if item is not None else None)
