"""The shop's own photo in the shape a model found. The models only say where the product is, they never draw it."""
import numpy as np
from PIL import Image

from check import border, numbers

MOST = 1000  # Pixels. More than any screen shows of it.


def pixels(picture):
    return np.asarray(picture, np.float32) / 255


def grey(values):
    return (np.clip(values, 0, 1) * 255).astype(np.uint8)


def blur(a, r):
    """The mean over a square, with running sums, so the size of the square costs nothing."""
    for axis in (0, 1):
        n = a.shape[axis]
        sums = np.cumsum(np.concatenate([np.zeros_like(np.take(a, [0], axis), np.float64), a], axis, dtype=np.float64), axis)
        high, low = np.minimum(np.arange(n) + r + 1, n), np.maximum(np.arange(n) - r, 0)
        count = (high - low).reshape([-1 if k == axis else 1 for k in range(a.ndim)])
        a = ((np.take(sums, high, axis) - np.take(sums, low, axis)) / count).astype(np.float32)
    return a


def square(a, r, pick):
    """The largest or smallest value in a square around each pixel. The same as Pillow's filters, which take 30 times as long."""
    for axis in (0, 1):
        a, span = np.pad(a, [(r, r) if k == axis else (0, 0) for k in (0, 1)], 'edge'), 1
        while span < 2 * r + 1:  # Two spans that overlap or touch make a longer one.
            step, n = min(span, 2 * r + 1 - span), a.shape[axis]
            a, span = pick(np.take(a, range(n - step), axis), np.take(a, range(step, n), axis)), span + step
    return a


def own_colours(photo, a):
    """What the product itself looks like where the edge lets the background through (blur fusion, Forte 2021)."""
    front, back, a3 = photo, photo, a[..., None]
    for r in (60, 6):
        share = blur(a, r)[..., None]
        near, behind = blur(front * a3, r) / (share + 1e-5), blur(back * (1 - a3), r) / (1 - share + 1e-5)
        front, back = np.clip(near + a3 * (photo - a3 * near - (1 - a3) * behind), 0, 1), behind
    return front


def fade(photo, a):
    """A cable that fades into the white of the photo would end in a white tip. It fades out there instead."""
    background, r = np.median(border(photo), 0), max(3, int(max(a.shape) * .013))
    thick = square(square(grey(a > .5), r, np.minimum), r + 1, np.maximum)
    contrast = square(grey(np.abs(photo - background).max(2) * (a > .3)), r // 2, np.maximum)
    keep = np.clip((blur(pixels(contrast), r // 2) - .1) / .22, 0, 1)
    tip = (a > .02) & (pixels(thick) <= .5) & (keep < 1)
    return a if tip.mean() > .003 else np.where(tip, np.minimum(a, keep), a)  # A white cable or lace is not a tip.


def together(photo, strong, second):
    """The shape of the strong model, plus small parts that only the other one found, such as a cable."""
    n, a, b = numbers(photo, strong, second), np.asarray(strong, np.float32), np.asarray(second, np.float32)
    more = np.maximum(b - a, 0).sum() / max(a.sum(), 1)
    return Image.fromarray(np.maximum(a, b).round().astype(np.uint8)) if n['plain'] >= .75 and n['holds'] >= .95 and more < .03 else strong


def cut(photo, shape):
    """The product on a see-through ground, trimmed to its edges."""
    photo = photo.copy()
    photo.thumbnail((MOST, MOST), Image.LANCZOS)
    colours, a = pixels(photo), pixels(shape.resize(photo.size, Image.LANCZOS))
    a = fade(colours, np.clip((a - .04) / .92, 0, 1))
    found = Image.fromarray((np.dstack([own_colours(colours, a), a]) * 255).round().astype(np.uint8), 'RGBA')
    return found.crop(found.getchannel('A').point(lambda value: 255 * (value > 12)).getbbox())
