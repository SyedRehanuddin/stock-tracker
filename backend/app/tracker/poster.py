"""The preview picture of a public page, in the website's colours and letters. It holds nothing about its owner."""
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from io import BytesIO

from PIL import Image

from .chart import FINE, INK, POSTER, READ, TONES, Pen, day, fitting, plain_name

WIDTH, HEIGHT, SIDE = 1200, 630, 64  # The shape LinkedIn, WhatsApp and others ask for.


@lru_cache(maxsize=32)  # Drawing takes a moment, and one post can bring many readers of the same picture.
def draw(name, headline, tone, words, checked_at, points, shop='Amazon.in', priced=True):
    """points: (time, price or None), oldest first. priced: whether the headline is a price."""
    image = Image.new('RGB', (WIDTH * FINE, HEIGHT * FINE), TONES[tone])
    pen = Pen(image)
    room = WIDTH - 2 * SIDE
    name = plain_name(name) or f'A product on {shop}'
    pen.text(SIDE, 92, name, fitting(pen, name, 46, 700, READ, room), 700)
    pen.text(SIDE - 4, 282, headline, fitting(pen, headline, 194, 900, POSTER, room), 900, POSTER)
    pen.text(SIDE, 370, words, fitting(pen, words, 38, 600, READ, room), 600)
    line(pen, points)
    pen.text(SIDE, HEIGHT - 40, 'BuyYet', 38, 900, POSTER, apart=1.3)  # As on the website
    if checked_at:
        pen.text(WIDTH - SIDE, HEIGHT - 40, f'{shop} price on {day(checked_at)}' if priced else f'Read from {shop} on {day(checked_at)}', 30, right=True)
    out = BytesIO()
    image.resize((WIDTH, HEIGHT), Image.Resampling.LANCZOS).save(out, 'PNG', optimize=True)
    return out.getvalue()


def line(pen, points):
    """The price history from edge to edge. A price stays until the next check, and a gap means sold out."""
    known = [price for _, price in points if price is not None]
    if not known:  # The line under every page of the website that has no price. It has no dot, so it is no price either.
        return pen.line([(0, 470), (157, 470), (157, 430), (374, 430), (374, 494), (565, 494), (565, 450), (768, 450), (768, 516), (998, 516), (998, 478), (WIDTH, 478)], 7)
    if len(points) < 2:  # It starts here, and the next checks go on from it.
        for x in range(SIDE + 40, WIDTH - SIDE, 40):
            pen.line([(x, 470), (x + 18, 470)], 4)
        return dot(pen, (SIDE + 14, 470))
    begin, span = points[0][0], max(1, (points[-1][0] - points[0][0]).total_seconds())
    low, high, top, bottom = float(min(known)), float(max(known)), 412, HEIGHT - 104
    right = WIDTH - SIDE

    def spot(at, price):
        share = (high - float(price)) / (high - low) if high > low else .5
        return (at - begin).total_seconds() / span * right, top + share * (bottom - top)
    run, stopped = [], None
    for at, price in points:
        if run:
            run.append((spot(at, known[0])[0], run[-1][1]))
        if price is None:
            if len(run) > 1:
                pen.line(run, 7)
            stopped, run = run[-1] if run else stopped, []
        else:
            run.append(spot(at, price))
    if len(run) > 1:
        pen.line(run, 7)
    if run:
        dot(pen, run[-1])
    elif stopped:  # An open ring, as on the website: nobody sells it now.
        dot(pen, stopped, pen.draw.im.getpixel((0, 0)))


def dot(pen, spot, inside=INK):
    x, y = (value * FINE for value in spot)
    for size, colour in ((14, INK), (8, inside)):
        pen.draw.ellipse([x - size * FINE, y - size * FINE, x + size * FINE, y + size * FINE], colour)


def gone():
    """For a link that no longer works. The line breaks off, as on the page itself, and is no product's price."""
    start, steps = datetime(2026, 1, 1, tzinfo=timezone.utc), (3, 2, 4, 1, None, None, None)
    return draw('A shared price', 'Link not working', 'none', 'Its owner stopped sharing it, or a part of the address is missing.', None,
                tuple((start + timedelta(days=n), price) for n, price in enumerate(steps)))
