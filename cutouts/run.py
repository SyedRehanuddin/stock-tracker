"""One run of the cut-out workflow: asks the site for new photos, cuts the products out and sends them back.

    python run.py first <folder with the models> <new.json> <folder for the work>
    SITE=https://… python run.py rest <the same three>

Prints no addresses or names, only how it went.
"""
import base64
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen

from PIL import Image

from check import numbers, refused
from cut import cut, together

HOSTS = {'m.media-amazon.com', 'rukminim2.flixcart.com'}
# How Linux hands out memory. In larger pieces, which saves the models a quarter of their time, and what is no longer needed goes
# back at once: the large model then takes 6.6 GB instead of 7.7, and GitHub's machine has 6.5 GB free and some room on its disk.
MEMORY = {'GLIBC_TUNABLES': ':'.join('glibc.malloc.' + rule for rule in ('hugetlb=1', 'mmap_threshold=1048576', 'trim_threshold=1048576', 'arena_max=1'))}
LARGEST_PHOTO, LARGEST = 20 * 1024 * 1024, 250 * 1024
Image.MAX_IMAGE_PIXELS = 40_000_000


def fetch(url, headers=None, data=None, timeout=100, most=LARGEST_PHOTO):
    with urlopen(Request(url, data, {'User-Agent': 'buyyet-cut-outs'} | (headers or {})), timeout=timeout) as answer:
        body = answer.read(most + 1)
    if len(body) > most:
        raise ValueError('Too large.')
    return body


def token(site):
    """GitHub signs who we are, for a few minutes. So each answer gets a fresh one."""
    answer = fetch(f"{os.environ['ACTIONS_ID_TOKEN_REQUEST_URL']}&audience={quote(site, safe='')}",
                   {'Authorization': 'Bearer ' + os.environ['ACTIONS_ID_TOKEN_REQUEST_TOKEN']})
    return json.loads(answer)['value']


def send(site, item, **result):
    fetch(f"{site}/api/tracker/cutouts/{item['id']}", {'Authorization': 'Bearer ' + token(site), 'Content-Type': 'application/json'},
          json.dumps({'photo': item['photo'], **result}).encode())


def read(url):
    """The photo without see-through parts, or an error."""
    if urlsplit(url).scheme != 'https' or urlsplit(url).netloc not in HOSTS:
        raise ValueError('Not a shop.')
    photo = Image.open(BytesIO(fetch(url, {'User-Agent': 'Mozilla/5.0'}))).convert('RGBA')
    ground = Image.new('RGBA', photo.size, 'white')
    ground.alpha_composite(photo)
    return ground.convert('RGB')


def small_enough(picture):
    for quality in (86, 78, 68, 55, 40):
        file = BytesIO()
        picture.save(file, 'WEBP', quality=quality, method=6)
        if file.tell() <= LARGEST:
            return file.getvalue()
    raise ValueError('Too large.')


def shapes(model, folder):
    subprocess.run([sys.executable, Path(__file__).with_name('shapes.py'), model, folder / 'photos', folder / model.stem],
                   check=True, env=os.environ | MEMORY)


def first(models, work, folder):
    """The photos and the small model. The workflow fetches the large model meanwhile."""
    (folder / 'photos').mkdir(parents=True)
    for number, item in enumerate(work):
        try:
            read(item['photo']).save(folder / 'photos' / f'{number}.png', compress_level=1)
        except Exception as error:  # One photo that cannot be read must not stop the others.
            print(f'{number}: the photo could not be read ({type(error).__name__})', flush=True)
    shapes(models / 'BEN2_Base.onnx', folder)


def rest(models, work, folder):
    """The large model, which needs all the memory, and then the answers to the site."""
    site, sent = os.environ['SITE'].rstrip('/'), 0
    shapes(models / 'model.onnx', folder)
    for number, item in enumerate(work):
        if not (folder / 'photos' / f'{number}.png').exists():
            continue
        photo, strong, second = (Image.open(folder / name / f'{number}.png') for name in ('photos', 'model', 'BEN2_Base'))
        reason = refused(numbers(photo, strong, second))
        try:
            send(site, item, **({'refused': reason} if reason else
                                {'picture': base64.b64encode(small_enough(cut(photo, together(photo, strong, second)))).decode()}))
            sent += 1
            print(f'{number}: {reason or "done"}', flush=True)
        except Exception as error:
            print(f'{number}: could not be sent ({type(error).__name__} {getattr(error, "code", "")})', flush=True)
    return 0 if sent else 1


if __name__ == '__main__':
    part, models, list_file, folder = sys.argv[1:]
    raise SystemExit({'first': first, 'rest': rest}[part](Path(models), json.loads(Path(list_file).read_text()), Path(folder)))
