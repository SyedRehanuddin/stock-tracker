"""The preview picture of a public page, in the website's colours and letters. It holds nothing about its owner."""
from functools import lru_cache
from io import BytesIO

from PIL import Image

from .chart import FINE, TONES, Pen, day, plain_name

WIDTH, HEIGHT, SIDE = 1200, 630, 64  # The shape LinkedIn, WhatsApp and others ask for.


def fitting(pen, words, size, weight, width, room):
    """The largest size up to `size` at which the words fit in one line."""
    length = pen.length(words, size, weight, width)
    return size if length <= room else int(size * room / length)


@lru_cache(maxsize=32)  # Drawing takes a moment, and one post can bring many readers of the same picture.
def draw(name, headline, tone, words, checked_at, points, shop='Amazon.in'):
    """points: (time, price or None), oldest first."""
    image = Image.new('RGB', (WIDTH * FINE, HEIGHT * FINE), TONES[tone])
    pen = Pen(image)
    room = WIDTH - 2 * SIDE
    name = plain_name(name) or f'A product on {shop}'
    pen.text(SIDE, 100, name, fitting(pen, name, 46, 700, 100, room), 700)
    pen.text(SIDE - 6, 292, headline, fitting(pen, headline, 196, 900, 100, room), 900)
    pen.text(SIDE, 362, words, fitting(pen, words, 38, 600, 100, room), 600)
    line(pen, points)
    pen.text(SIDE, HEIGHT - 40, 'Stock Tracker', 30, 800)
    if checked_at:
        pen.text(WIDTH - SIDE, HEIGHT - 40, f'{shop} price on {day(checked_at)}', 30, right=True)
    out = BytesIO()
    image.resize((WIDTH, HEIGHT), Image.Resampling.LANCZOS).save(out, 'PNG', optimize=True)
    return out.getvalue()


def line(pen, points):
    """The price history from edge to edge. A price stays until the next check, and a gap means sold out."""
    known = [price for _, price in points if price is not None]
    if len(points) < 2 or not known:
        return
    begin, span = points[0][0], max(1, (points[-1][0] - points[0][0]).total_seconds())
    low, high, top, bottom = float(min(known)), float(max(known)), 412, HEIGHT - 104
    right = WIDTH - SIDE

    def spot(at, price):
        share = (high - float(price)) / (high - low) if high > low else .5
        return (at - begin).total_seconds() / span * right, top + share * (bottom - top)
    run = []
    for at, price in points:
        if run:
            run.append((spot(at, known[0])[0], run[-1][1]))
        if price is None:
            if len(run) > 1:
                pen.line(run, 7)
            run = []
        else:
            run.append(spot(at, price))
    if len(run) > 1:
        pen.line(run, 7)
    if run:
        x, y = (value * FINE for value in run[-1])
        pen.draw.ellipse([x - 14 * FINE, y - 14 * FINE, x + 14 * FINE, y + 14 * FINE], '#17130a')
