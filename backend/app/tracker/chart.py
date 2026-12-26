"""The price history as a picture for Telegram, in the website's colours and letters."""
from io import BytesIO
from math import ceil, floor, log10
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .cards import answer, at_shop, inr, short_name
from .insight import INDIA
from .shops import shop

FONTS = Path(__file__).parent / 'fonts'
# The website's two fonts: READ for what is read, POSTER for the answer and the prices. To change one, put its two files in fonts/ and its name here.
READ, POSTER = 'public-sans-{}-wght-normal.woff2', 'big-shoulders-{}-opsz-normal.woff2'
WIDTH, HEIGHT, SIDE, FINE = 1200, 1000, 64, 2  # Drawn twice as large, then made smaller for smooth lines.
INK, TONES = '#17130a', {'buy': '#3ccb7b', 'near': '#ff8a3d', 'wait': '#ffc21a', 'none': '#d2ccbf'}


class Pen:
    def __init__(self, image):
        self.draw, self.fonts = ImageDraw.Draw(image), {}

    def font(self, file, size, weight, family):
        spec = (file, size, weight, family)
        if spec not in self.fonts:
            font = self.fonts[spec] = ImageFont.truetype(FONTS / family.format(file), size * FINE)
            # A font can also have a shape for each size.
            font.set_variation_by_axes([min(max(weight if axis['name'] == b'Weight' else size, axis['minimum']), axis['maximum']) for axis in font.get_variation_axes()])
        return self.fonts[spec]

    def parts(self, words, size, weight, family):
        """The rupee sign is in the second font file."""
        return [(part, self.font('latin-ext' if part == '₹' else 'latin', size, weight, family))
                for part in words.replace('₹', '\0₹\0').split('\0') if part]

    def length(self, words, size, weight, family):
        return sum(font.getlength(part) for part, font in self.parts(words, size, weight, family)) / FINE

    def text(self, x, y, words, size, weight=500, family=READ, right=False, apart=0):
        """y is the line the letters stand on. apart: more room between them."""
        if apart:
            for index, letter in enumerate(words):
                self.text(x + self.length(words[:index], size, weight, family) + index * apart, y, letter, size, weight, family)
            return
        parts, length = self.parts(words, size, weight, family), self.length(words, size, weight, family)
        x -= length if right else 0
        for part, font in parts:
            self.draw.text((x * FINE, y * FINE), part, INK, font, anchor='ls')
            x += font.getlength(part) / FINE
        return length

    def line(self, points, width):
        self.draw.line([(x * FINE, y * FINE) for x, y in points], INK, width * FINE, joint='curve')


def fitting(pen, words, size, weight, family, room):
    """The largest size up to `size` at which the words fit in one line."""
    length = pen.length(words, size, weight, family)
    return size if length <= room else int(size * room / length)


def plain_name(name):
    """Without the letters and signs the font does not have."""
    return ' '.join(''.join(c for c in name if ord(c) < 0x180 or c in '–—’‘“”').split())


def nice_step(span):
    size = 10 ** floor(log10(span))
    return next(n * size for n in (1, 2, 2.5, 5, 10) if n * size >= span)


def day(at):
    at = at.astimezone(INDIA)
    return f'{at.day} {at:%b}'


def draw(product, points, shops=()):
    """points: the website's PricePoint list, oldest first. None when there is not enough for a line yet.
    shops: the two shops' own lines, which are drawn instead of the best price of both."""
    priced = [float(p.price) for line in shops or [None] for p in (line.points if line else points) if p.price is not None]
    if len(points) < 2 or not priced:
        return None
    tone, words, _ = answer(product)
    image = Image.new('RGB', (WIDTH * FINE, HEIGHT * FINE), TONES[tone])
    pen = Pen(image)
    name = plain_name(short_name(product.name, product.asin))
    pen.text(SIDE, 82, name, fitting(pen, name, 38, 600, READ, WIDTH - 2 * SIDE), 600)
    pen.text(SIDE - 4, 228, words, 144, 900, POSTER)
    facts = [(f'Now{at_shop(product)}' if product.available else 'Last price', product.price), ('Target', product.target), ('Lowest', min(p.price for p in points if p.price is not None))]
    for index, (name, value) in enumerate((name, value) for name, value in facts if value is not None):
        pen.text(SIDE + index * 370, 302, name, 32)
        pen.text(SIDE + index * 370, 368, inr(value), 62, 900, POSTER)

    low, high, target = min(priced), max(priced), None if product.target is None else float(product.target)
    room = (high - low or high * .1) * 2  # A target far away would press the line flat.
    if target is not None and low - room < target < high + room:
        low, high = min(low, target), max(high, target)
    else:
        target = None
    step = nice_step((high - low or high * .1) / 3)
    bottom_price, top_price = floor((low - step * .25) / step) * step, ceil((high + step * .1) / step) * step
    marks = [bottom_price + index * step for index in range(round((top_price - bottom_price) / step) + 1)]
    numbers = max(pen.font('latin', 30, 500, READ).getlength(inr(mark)[1:]) for mark in marks) / FINE
    left, right, top, bottom = round(SIDE + numbers + 26), WIDTH - SIDE - 14, 436, HEIGHT - 116
    begin = points[0].checked_at
    span = max(1, (points[-1].checked_at - begin).total_seconds())

    def x(at):
        return left + (at - begin).total_seconds() / span * (right - left)

    def y(price):
        return top + (top_price - float(price)) / (top_price - bottom_price) * (bottom - top)

    grid = tuple(round(a * .72 + b * .28) for a, b in zip(image.getpixel((0, 0)), (23, 19, 10)))
    for value in marks:
        pen.draw.line([(left * FINE, y(value) * FINE), ((WIDTH - SIDE) * FINE, y(value) * FINE)], grid, 2 * FINE)
        pen.text(SIDE + numbers, y(value) + 11, inr(value)[1:], 30, right=True)
    if target is not None:
        for start in range(left, WIDTH - SIDE, 26):
            pen.line([(start, y(target)), (min(start + 15, WIDTH - SIDE), y(target))], 4)

    tone_of_page, ends = image.getpixel((0, 0)), points[-1].checked_at

    def price_line(some, hollow=False):
        """Returns where it ends."""
        runs, run = [], []  # A price stays until the next check says otherwise. A gap means sold out.
        for point in some:
            at = x(point.checked_at)
            if run:
                run.append((at, run[-1][1]))
            if point.price is None:
                runs.append(run)
                run = []
            else:
                run.append((at, y(point.price)))
        if run and shops:  # Two shops are checked at different times, and both prices hold until now.
            run.append((x(ends), run[-1][1]))
        for part in (*runs, run):
            if len(part) > 1:
                pen.line(part, 13 if hollow else 7)
                if hollow:
                    pen.draw.line([(px * FINE, py * FINE) for px, py in part], tone_of_page, 5 * FINE, joint='curve')
        last = next((p for p in reversed(some) if p.price is not None), None)
        return last and (run[-1][0] if run else x(last.checked_at), y(last.price))

    def dot(cx, cy, hollow=False):
        for size, colour in ((15, INK), (8, tone_of_page))[:2 if hollow else 1]:
            pen.draw.ellipse([(cx - size) * FINE, (cy - size) * FINE, (cx + size) * FINE, (cy + size) * FINE], colour)

    if shops:
        found = [(line, price_line(line.points, hollow=index == 1), index == 1) for index, line in enumerate(shops)]
        found = sorted((row for row in found if row[1]), key=lambda row: row[1][1])  # The dearer one is higher up.
        for index, (line, (cx, cy), hollow) in enumerate(found):
            dot(cx, cy, hollow)
            below = index == len(found) - 1 and len(found) > 1
            word, height = shop(line.asin), min(cy + 52, bottom + 30) if below else max(cy - 28, top - 6)
            start = cx + 10 - pen.length(word, 32, 700, READ)
            pen.draw.rectangle([(start - 10) * FINE, (height - 27) * FINE, (cx + 16) * FINE, (height + 9) * FINE], tone_of_page)  # Over any other line
            pen.text(cx + 10, height, word, 32, 700, right=True)
    else:
        dot(*price_line(points))
    first, final = day(begin), day(points[-1].checked_at)
    pen.text(left, HEIGHT - 46, first, 32)
    if final != first:
        pen.text(WIDTH - SIDE, HEIGHT - 46, final, 32, right=True)
    out = BytesIO()
    image.resize((WIDTH, HEIGHT), Image.Resampling.LANCZOS).save(out, 'PNG', optimize=True)
    return out.getvalue()
