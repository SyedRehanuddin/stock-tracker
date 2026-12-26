"""Is a cut-out good enough? When in doubt it is refused, and the page shows the shop's whole photo.

The limits were chosen on 39 photos and then tried on 40 others: 34 of those passed and looked right, 6 were
refused. What it cannot see is clear glass: the white behind it looks the same as a white product.
"""
import numpy as np
from PIL import Image, ImageFilter


def border(a, width=4):
    return np.concatenate([side.reshape(-1, a.shape[2]) for side in (a[:width], a[-width:], a[:, :width], a[:, -width:])])


def shrink(marks, size):
    """Only marks that are wider than an ordinary soft edge are left."""
    return np.asarray(Image.fromarray(marks.astype(np.uint8) * 255).filter(ImageFilter.MinFilter(size))) > 0


def numbers(photo, strong, second):
    small = photo.copy()
    small.thumbnail((512, 512), Image.LANCZOS)
    colours = np.asarray(small, np.float32) / 255
    a, b = (np.asarray(shape.resize(small.size, Image.LANCZOS), np.float32) / 255 for shape in (strong, second))
    on, other, edge = a > .5, b > .5, border(colours)
    area, background = max(on.mean(), 1e-4), np.median(edge, 0)
    plain = (np.abs(edge - background).max(1) < .045).mean()
    colourful = np.abs(colours.max(2) - colours.min(2) - (background.max() - background.min()))
    left = shrink((a < .12) & ((np.abs(colours - background).max(2) > .45) | (colourful > .16)), 3)
    found = {
        'area': area,                                            # Part of the photo the product covers
        'plain': plain,                                          # Part of the photo's border that has one colour
        'unsure': shrink((a > .12) & (a < .88), 5).mean() / area,  # Neither product nor background
        'left': left.mean() / area if plain > .9 else 0,         # Clearly not background, but left out
        'rim': np.concatenate([on[0], on[-1], on[:, 0], on[:, -1]]).mean(),
        'agree': (on & other).sum() / max((on | other).sum(), 1),
        'holds': (on & other).sum() / max(other.sum(), 1),       # How much of the second shape is in the first
    }
    return {name: round(float(value), 3) for name, value in found.items()}


def refused(n):
    """The reason in a few words, or None."""
    if n['area'] < .02:
        return 'nearly nothing found'
    if n['unsure'] > .03:
        return 'half see-through'
    if n['left'] > .05:
        return 'a part is missing'
    if n['rim'] > .1:
        return 'cut off by the photo'
    if (n['agree'] if n['plain'] < .9 else n['holds']) < .95:
        return 'the two models disagree'
    return None
