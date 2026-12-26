"""What the GitHub machine does with the shapes the two models find. Drawn pictures, no models and no internet."""
from pathlib import Path
import sys

import pytest

np = pytest.importorskip('numpy')
from PIL import Image, ImageDraw, ImageFilter  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'cutouts'))
from check import numbers, refused  # noqa: E402
from cut import cut, square, together  # noqa: E402
sys.path.pop(0)

SIZE = (600, 600)


def draw(mode, ground, colour, *boxes):
    picture = Image.new(mode, SIZE, ground)
    for box in boxes:
        ImageDraw.Draw(picture).rectangle(box, fill=colour)
    return picture


def shape(*boxes, soft=1.5):
    return draw('L', 0, 255, *boxes).filter(ImageFilter.GaussianBlur(soft))


BOX, CABLE = (150, 200, 450, 400), (290, 120, 310, 200)
PHOTO = draw('RGB', 'white', (40, 50, 160), BOX)


def test_a_clean_product_is_cut_to_its_edges_in_its_own_colours():
    assert refused(numbers(PHOTO, shape(BOX), shape(BOX))) is None
    found = cut(PHOTO, shape(BOX))
    assert found.mode == 'RGBA' and abs(found.width - 301) < 10 and abs(found.height - 201) < 10
    pixels = np.asarray(found, int)
    assert pixels[100, 150].tolist() == [40, 50, 160, 255]
    edge = pixels[(pixels[..., 3] > 60) & (pixels[..., 3] < 200)][:, :3]
    assert len(edge) and edge.max(0)[0] < 110  # No white line around it, on any page colour.


@pytest.mark.parametrize('reason, photo, strong, second', [
    ('nearly nothing found', PHOTO, shape((290, 290, 310, 310)), shape(BOX)),
    ('half see-through', PHOTO, draw('L', 0, 130, BOX), shape(BOX)),
    ('a part is missing', PHOTO, shape((150, 200, 380, 400)), shape(BOX)),
    ('cut off by the photo', draw('RGB', 'white', (40, 50, 160), (0, 200, 600, 600)), shape((0, 200, 600, 600)), shape((0, 200, 600, 600))),
    ('the two models disagree', PHOTO, shape(BOX), shape((100, 150, 500, 450)))])
def test_a_doubtful_one_is_refused(reason, photo, strong, second):
    assert refused(numbers(photo, strong, second)) == reason


def test_a_small_part_only_the_second_model_found_is_added_and_a_large_one_is_not():
    photo = draw('RGB', 'white', (40, 50, 160), BOX, CABLE)
    assert np.asarray(together(photo, shape(BOX), shape(BOX, CABLE)))[150, 300] > 200
    large = shape(BOX, (100, 100, 200, 200))
    assert np.asarray(together(photo, shape(BOX), large))[110, 110] == 0


@pytest.mark.parametrize('r', [1, 5, 6, 13])
def test_the_fast_squares_give_the_same_values_as_pillow(r):
    marks = np.random.default_rng(r).integers(0, 256, (47, 61), np.uint8)
    for pick, slow in ((np.maximum, ImageFilter.MaxFilter), (np.minimum, ImageFilter.MinFilter)):
        assert np.array_equal(square(marks, r, pick), np.asarray(Image.fromarray(marks).filter(slow(2 * r + 1))))
