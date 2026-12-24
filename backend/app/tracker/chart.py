"""The price history as a picture for Telegram, in the website's colours and letters."""
from io import BytesIO
from math import ceil, floor, log10
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .cards import answer, inr, short_name
from .insight import INDIA

FONTS = Path(__file__).parent / 'fonts'
WIDTH, HEIGHT, SIDE, FINE = 1200, 1000, 64, 2  # Drawn twice as large, then made smaller for smooth lines.
INK, TONES = '#17130a', {'buy': '#3ccb7b', 'near': '#ff8a3d', 'wait': '#ffc21a', 'none': '#d2ccbf'}


class Pen:
    def __init__(self, image):
        self.draw, self.fonts = ImageDraw.Draw(image), {}

    def font(self, file, size, weight, width):
        spec = (file, size, weight, width)
        if spec not in self.fonts:
            font = self.fonts[spec] = ImageFont.truetype(FONTS / f'archivo-{file}-standard-normal.woff2', size * FINE)
            font.set_variation_by_axes([weight, width])
        return self.fonts[spec]

    def parts(self, words, size, weight, width):
        """The rupee sign is in the second font file."""
        return [(part, self.font('latin-ext' if part == '₹' else 'latin', size, weight, width))
                for part in words.replace('₹', '\0₹\0').split('\0') if part]

    def length(self, words, size, weight, width):
        return sum(font.getlength(part) for part, font in self.parts(words, size, weight, width)) / FINE

    def text(self, x, y, words, size, weight=500, width=100, right=False):
        """y is the line the letters stand on."""
        parts, length = self.parts(words, size, weight, width), self.length(words, size, weight, width)
        x -= length if right else 0
        for part, font in parts:
            self.draw.text((x * FINE, y * FINE), part, INK, font, anchor='ls')
            x += font.getlength(part) / FINE
        return length

    def line(self, points, width):
        self.draw.line([(x * FINE, y * FINE) for x, y in points], INK, width * FINE, joint='curve')


def plain_name(name):
    """Without the letters and signs the font does not have."""
    return ' '.join(''.join(c for c in name if ord(c) < 0x180 or c in '–—’‘“”').split())


def nice_step(span):
    size = 10 ** floor(log10(span))
    return next(n * size for n in (1, 2, 2.5, 5, 10) if n * size >= span)


def day(at):
    at = at.astimezone(INDIA)
    return f'{at.day} {at:%b}'


def draw(product, points):
    """points: the website's PricePoint list, oldest first. None when there is not enough for a line yet."""
    priced = [float(p.price) for p in points if p.price is not None]
    if len(points) < 2 or not priced:
        return None
    tone, words, _ = answer(product)
    image = Image.new('RGB', (WIDTH * FINE, HEIGHT * FINE), TONES[tone])
    pen = Pen(image)
    pen.text(SIDE, 92, plain_name(short_name(product.name, product.asin)), 38, 600)
    pen.text(SIDE - 6, 226, words, 136, 900, {'buy': 125, 'near': 112, 'wait': 84}.get(tone, 80))
    facts = [('Now' if product.available else 'Last price', product.price), ('Target', product.target), ('Lowest', min(p.price for p in points if p.price is not None))]
    for index, (name, value) in enumerate((name, value) for name, value in facts if value is not None):
        pen.text(SIDE + index * 370, 306, name, 32)
        pen.text(SIDE + index * 370, 360, inr(value), 50, 800)

    low, high, target = min(priced), max(priced), None if product.target is None else float(product.target)
    room = (high - low or high * .1) * 2  # A target far away would press the line flat.
    if target is not None and low - room < target < high + room:
        low, high = min(low, target), max(high, target)
    else:
        target = None
    step = nice_step((high - low or high * .1) / 3)
    bottom_price, top_price = floor((low - step * .25) / step) * step, ceil((high + step * .1) / step) * step
    marks = [bottom_price + index * step for index in range(round((top_price - bottom_price) / step) + 1)]
    numbers = max(pen.font('latin', 30, 500, 100).getlength(inr(mark)[1:]) for mark in marks) / FINE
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

    run = []  # A price stays until the next check says otherwise. A gap means sold out.
    for point in points:
        at = x(point.checked_at)
        if run:
            run.append((at, run[-1][1]))
        if point.price is None:
            if run:
                pen.line(run, 7)
            run = []
        else:
            run.append((at, y(point.price)))
    if len(run) > 1:
        pen.line(run, 7)
    last = next(p for p in reversed(points) if p.price is not None)
    cx, cy = x(last.checked_at) * FINE, y(last.price) * FINE
    pen.draw.ellipse([cx - 15 * FINE, cy - 15 * FINE, cx + 15 * FINE, cy + 15 * FINE], INK)
    first, final = day(begin), day(points[-1].checked_at)
    pen.text(left, HEIGHT - 46, first, 32)
    if final != first:
        pen.text(WIDTH - SIDE, HEIGHT - 46, final, 32, right=True)
    out = BytesIO()
    image.resize((WIDTH, HEIGHT), Image.Resampling.LANCZOS).save(out, 'PNG', optimize=True)
    return out.getvalue()
