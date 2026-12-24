"""What the bot says: words and buttons only. Nothing here reads the database or the internet.

A button's data is `verb:product[:value]` and at most 64 bytes. A `+` in front asks for the answer in
a new message, so an alert stays in the chat as it was sent.
"""
from decimal import ROUND_FLOOR, Decimal, InvalidOperation
from html import escape
import re

from .details import photo as known_photo
from .insight import INDIA
from .shops import code_in, is_flipkart, shop, url as shop_url
from .telegram import Card

NEAR = Decimal('.05')
WEEK, NOW_SOLD_BY = 'Your week', 'Now sold by'  # How a weekly summary and a line about a new seller begin.
DOTS = {'buy': '🟢', 'near': '🟠', 'wait': '🟡', 'none': '⚪'}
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


def short_name(name, asin):
    """Amazon names carry the whole specification. Keep the part people say out loud, like the website."""
    if not name:
        return f'{shop(asin)} product {asin}'
    first = re.split(r'\s*[|(,;]|\s[-–—:]\s|\swith\s', name, flags=re.I)[0].strip() or name
    short = first if len(first) <= 44 else re.sub(r'\s+\S*$', '', first[:45])
    return re.sub(r'(?:\s+(?:in|for|and|of|the|by|to|from|&|-))+$', '', short, flags=re.I)


def picture(address):
    if not address or not known_photo(address):
        return None
    return re.sub(r'(?:\._[^/]*_)?(\.(?:jpg|jpeg|png|webp))$', r'._SL800_\1', address, flags=re.I)  # Not the huge original.


def answer(product):
    """The website's answer to "should I buy it today?": its colour, its words, and why."""
    if product.checked_at is None:
        return 'none', 'Checking.', 'The first price arrives with the next check.'
    if product.available is False or product.price is None:
        return 'none', 'Sold out.', 'You get a message when it is back in stock.'
    if product.target is None:
        return 'none', 'Your call.', 'Set a target and I’ll answer for you.'
    gap = product.price - product.target
    if gap <= 0:
        return 'buy', 'Buy it.', 'It is exactly at your target.' if gap == 0 else f'It is {inr(-gap)} below your target.'
    near = gap / product.price <= NEAR
    return 'near' if near else 'wait', 'Almost.' if near else 'Not yet.', f'It is {inr(gap)} above your target.'


def good_price(product, found):
    """One line from our own saved prices, or None when there is nothing useful to say."""
    if found.kind in ('early', 'none') or found.usual is None or product.price is None:
        return None
    if found.kind == 'usual':
        return f'About the usual price, {inr(found.usual)}.'
    apart = max(1, round(abs(1 - product.price / found.usual) * 100))
    if found.kind == 'high':
        return f'{apart}% more than the usual {inr(found.usual)}.'
    return f'{apart}% less than the usual {inr(found.usual)}' + (', and the lowest yet.' if found.kind == 'lowest' else '.')


def button(words, data=None, *, url=None, style=None):
    return {'text': words, **({'url': url} if url else {'callback_data': data}), **({'style': style} if style else {})}


def key(product):
    return product.id.hex


def title(product):
    return escape(short_name(product.name, product.asin))


def product(p, found=None, note=None):
    """found: the website's Details, for the seller and the good-price answer."""
    tone, words, why = answer(p)
    lines = [f'<b>{title(p)}</b>', '', f'{DOTS[tone]} <b>{words}</b> {why}', '']
    if p.price is not None:
        crossed = f'  <s>{inr(p.list_price)}</s>' if p.list_price is not None and p.list_price > p.price else ''
        lines.append(f'{"Price" if p.available else "Last price"}: <b>{inr(p.price)}</b>{crossed}')
    if p.target is not None:
        lines.append(f'Your target: {inr(p.target)}')
    if p.lowest is not None and p.lowest != p.highest:
        lines.append(f'Range so far: {inr(p.lowest)} to {inr(p.highest)}')
    if found is not None:
        if verdict := good_price(p, found.good_price):
            lines.append(verdict)
        if found.seller and p.available:
            lines.append(f'Sold by {escape(found.seller)}')
    if p.rating is not None:
        lines.append(f'Rated {p.rating} out of 5')
    if p.pin:
        lines.append(f'PIN code {p.pin}')
    if p.checked_at is not None:
        lines += ['', f'<i>Checked {moment(p.checked_at)}{". The last try didn’t work" if p.failed_checks else ""}.</i>']
    if p.paused:
        lines += ['', '🔕 Messages about this product are paused.']
    if note:
        lines += ['', escape(note)]
    id = key(p)
    return Card('\n'.join(lines), [
        [button(f'Open on {shop(p.asin)}', url=p.url, style='success' if tone == 'buy' else 'primary')],
        [button('Check now', f'c:{id}'), button('Price chart', f'g:{id}')],
        [button('Target price', f't:{id}'), *([] if is_flipkart(p.asin) else [button('PIN code', f'z:{id}')])],
        [button('Resume messages', f's:{id}:0') if p.paused else button('Pause messages', f's:{id}:1'), button('Remove', f'r:{id}')],
        [button('‹ All products', 'l')]], picture(p.image_url))


def products(items, capacity, site):
    if not items:
        return Card('<b>Start with one thing.</b>\n\nSend me an Amazon.in or Flipkart link, or share a product from the Amazon app to this chat.',
                    [[button('Open the website', url=site + '/#/products')]])
    tones = [answer(p)[0] for p in items]
    buy = tones.count('buy')
    head = (('One' if buy == 1 else str(buy)) + ' to buy today.' if buy else 'Nearly there.' if 'near' in tones
            else 'Nothing to buy today.' if 'wait' in tones else 'Your products.')
    lines = [f'<b>{head}</b>']
    for p, tone in zip(items, tones):
        words = [f'<b>{inr(p.price)}</b>'] if p.price is not None and p.available else []
        if p.target is not None:
            words.append(f'target {inr(p.target)}')
        lines += ['', f'{DOTS[tone]} {title(p)}{" 🔕" if p.paused else ""}', ' '.join([answer(p)[1], ', '.join(words)]).strip()]
    last = [button('Open the website', url=site + '/#/products')]
    if len(items) < capacity:
        last.insert(0, button('Add a product', 'a'))
    return Card('\n'.join(lines), [*([button(short_name(p.name, p.asin), f'p:{key(p)}')] for p in items), last])


def help_card(site):
    return Card('<b>Stock Tracker</b>\n\nI watch Amazon.in and Flipkart prices and tell you when to buy. This is the same account as the website, '
        'so what you change here changes there too.\n\n<b>Add:</b> send an Amazon.in or Flipkart link, or share a product to this chat.\n'
        '<b>Target:</b> /target 3999 changes the price you want to pay.\n<b>See:</b> /list, /chart\n<b>Check a price now:</b> /check\n'
        '<b>Choose your messages:</b> /alerts\n<b>Fewer messages:</b> /pause, /resume\n<b>Stop watching:</b> /remove\n\nPrices are checked two to four times a day.',
        [[button('My products', 'l', style='primary')], [button('Add a product', 'a'), button('Open the website', url=site)]])


def how_to_add():
    return Card('Send me the product’s Amazon.in or Flipkart link.\n\nIn the Amazon app: open the product, press <b>Share</b>, and pick this chat. For Flipkart, copy the address from your browser.',
                [[button('‹ All products', 'l')]])


def connect(site):
    return Card('<b>Connect your account first.</b>\n\nOpen Settings on the website, press <b>Connect Telegram</b>, and follow the link it shows. '
                'It is free, and you only do it once.', [[button('Open the website', url=site + '/#/settings', style='primary')]])


def switch(code):
    return Card('This chat is already connected to another Stock Tracker account.\n\nMove it to the account that made this link? '
        'Only say yes if you made the link yourself. The other account then gets no more messages here.',
        [[button('Move it', f'k:{code}', style='danger'), button('Keep it as it is', 'n')]])


def pick(question, items, verb, value=''):
    """Which product? The same question for every command."""
    return Card(escape(question), [*([button(short_name(p.name, p.asin), f'{verb}:{key(p)}{value}')] for p in items),
                                   [button('‹ All products', 'l')]])


def pause_which(items, pausing):
    word = 'Pause' if pausing else 'Resume'
    card = pick(f'{word} messages about which product? Prices are still checked and saved.' if pausing
                else 'Start messages again about which product?', items, 's', f':{int(pausing)}')
    return Card(card.text, [[button(f'{word} all of them', f's:all:{int(pausing)}')], *card.buttons])


def shop_price(value):
    """A round amount at or below this one."""
    step = 1 if value < 200 else 10 if value < 10_000 else 100
    return (value / step).to_integral_value(ROUND_FLOOR) * step


def target(p):
    lines = [f'<b>{title(p)}</b>', '', 'I send a message when the price is at or below your target.', '']
    lines.append(f'Price: <b>{inr(p.price)}</b>' if p.price is not None else 'There is no price yet.')
    lines.append(f'Your target: {inr(p.target)}' if p.target is not None else 'You haven’t set a target, so I tell you about every drop.')
    rows, id = [], key(p)
    if p.price is not None:
        offers = {shop_price(p.price * (100 - off) / 100): f'{off}% less' for off in (20, 10, 5)}
        rows = [[button(f'{inr(amount)}, {words}', f't:{id}:{amount:f}')] for amount, words in reversed(offers.items())
                if amount > 0 and amount != p.target]
    rows.append([button('Type a price', f'y:{id}', style='primary')])
    if p.target is not None:
        rows.append([button('No target', f't:{id}:0')])
    return Card('\n'.join(lines), [*rows, [button('‹ Back', f'p:{id}')]], picture(p.image_url))


def pin(p):
    state = f'Now: {p.pin}.' if p.pin else 'You haven’t set one.'
    rows = [[button('Type a PIN code', f'x:{key(p)}', style='primary')]]
    if p.pin:
        rows.append([button('Remove the PIN code', f'z:{key(p)}:0')])
    return Card(f'<b>{title(p)}</b>\n\nI check the price again for your PIN code before I send a message. {state}',
                [*rows, [button('‹ Back', f'p:{key(p)}')]], picture(p.image_url))


def ask(p, what):
    """The answer comes back as a reply to this message, and the link in it says which product and what was asked."""
    words = 'What price do you want to pay' if what == 'target' else 'What is your PIN code'
    return Card(f'{words} for the <a href="{p.url}#{what}">{title(p)}</a>?', ask='Such as 3999' if what == 'target' else 'Six digits')


def asked(message):
    """Read the product and the question back from such a message."""
    for entity in (message or {}).get('entities') or []:
        address, _, what = (entity.get('url') or '').partition('#')
        code = code_in(address)
        if code and what in ('target', 'pin') and address == shop_url(code):
            return code, what
    return None


def remove(p):
    return Card(f'<b>Stop watching the {title(p)}?</b>\n\nYou get no more messages about it. If you add it again later, its saved prices are still there.',
                [[button('Yes, stop', f'r:{key(p)}:1', style='danger'), button('Keep it', f'p:{key(p)}')]], picture(p.image_url))


def chart(p, png):
    return Card(f'<b>{title(p)}</b>', [[button('‹ Back', f'p:{key(p)}'), button(f'Open on {shop(p.asin)}', url=p.url)]], png)


def read_alert(message):
    """A saved alert as its headline, the full product name, (words, amount or None) for each line, and the link."""
    reason, *rest = message.split('\n')
    lines = []
    for line in rest[1:-1]:
        words, _, amount = line.partition(': ')
        try:
            lines.append((words, inr(Decimal(re.sub('[₹,]', '', amount)))))
        except InvalidOperation:
            lines.append((line, None))
    return HEADLINES.get(reason, reason), rest[0] if rest else '', lines, rest[-1] if rest else ''


CHOICES = (('lowest', 'Lowest price so far'), ('big_drop', 'Drop of 10% or more'), ('new_seller', 'New seller'),
           ('weekly', 'Weekly summary'))
QUIET = 22, 7  # What the button in the chat sets. The website has every hour.


def hour(value):
    return f'{value % 12 or 12} {"AM" if value < 12 else "PM"}'


def choices(mine):
    """mine: the website's Choices."""
    rows = [[button(('✅ ' if getattr(mine, name) else '▫️ ') + words, f'e:{name}:{int(not getattr(mine, name))}')] for name, words in CHOICES]
    quiet = mine.quiet_from is not None
    start, end = (mine.quiet_from, mine.quiet_until) if quiet else QUIET
    rows.append([button(f'{"✅" if quiet else "▫️"} Quiet from {hour(start)} to {hour(end)}', f'e:quiet:{int(not quiet)}')])
    return Card('<b>What should I tell you about?</b>\n\nYou always hear when a product reaches your target or is back in stock. Press the others to turn them on or off. '
        'They apply to all your products, here and by email.\n\n'
        '<b>Lowest price so far</b> starts after 7 days of checks.\n<b>Drop of 10% or more</b> compares with the highest price of the last 7 days.\n'
        '<b>New seller</b> means a shop I haven’t seen on that product before is selling it.\n<b>Weekly summary</b> comes on Sunday after 10 AM.\n'
        '<b>Quiet hours</b> hold messages back until they end. Other hours can be set on the website.',
        [*rows, [button('‹ All products', 'l')]])


def read_week(message):
    """A saved weekly summary as its second line and (product, what it did) for each product."""
    head, *parts = message.split('\n\n')
    return head.partition('\n')[2], [part.partition('\n')[::2] for part in parts]


def week(message, site):
    lines = [f'<b>{WEEK}</b>']
    for name, words in read_week(message)[1]:
        lines += ['', f'<b>{escape(name)}</b>', escape(words)]
    return Card('\n'.join(lines), [[button('My products', '+l', style='primary'), *([button('Open the website', url=site + '/#/products')] if site else [])],
                                   [button('Choose your messages', '+e')]])


def alert(message, watch, item, lowest, seller, *, late=None, site=None):
    """The saved alert text, dressed up. Its own words are used, because the price in it was the one confirmed."""
    if message.startswith(WEEK + '\n'):
        return week(message, site)
    headline, _, found, link = read_alert(message)
    code = code_in(link)
    place = f'Open on {shop(code)}' if code else 'Open'
    if watch is None or code is None:
        return Card(escape(message + (f'\n{late}' if late else '')), [[button(place, url=link)]] if link.startswith('https://') else [])
    lines = [f'<b>{escape(headline)}</b>', title_of(item), '']
    for words, amount in found:
        lines.append(f'<i>{escape(words)}</i>' if amount is None
                     else f'{escape(words)}: <b>{amount}</b>' if words == 'Price' else f'{escape(words)}: {amount}')
    if lowest is not None:
        lines.append(f'Lowest seen: {inr(lowest)}')
    if seller and not any(words.startswith(NOW_SOLD_BY) for words, _ in found):
        lines.append(f'Sold by {escape(seller)}')
    if late:
        lines += ['', f'<i>{late}</i>']
    id = watch.id.hex
    return Card('\n'.join(lines), [[button(place, url=link, style='success')],
        [button('Price chart', f'+g:{id}'), button('Change target', f'+t:{id}')], [button('Pause messages', f'+s:{id}:1')]],
        picture(item.image_url))


def title_of(item):
    return escape(short_name(item.name, item.asin))
