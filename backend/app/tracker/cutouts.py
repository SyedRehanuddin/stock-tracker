"""Products without their background. Each photo is cut out once, by a free GitHub machine (cutouts/run.py),
because the work needs 7 GB of memory and this server has half of one.

The machine asks which photos are new and brings back a picture, or says why it refused its own result
(cutout_routes.py). Until a picture is here, the pages show the shop's whole photo.

GitHub looks for new photos every two hours, and often later than that. With GITHUB_START_KEY the site asks it to
start as soon as a new photo is known. That key belongs to one repository and can only start and stop its workflows.
"""
import base64
import binascii
from datetime import timedelta
from io import BytesIO
import re
from urllib.parse import urlsplit

from PIL import Image
from sqlalchemy import or_, select

from ..auth.service import AuthFailure
from ..database.base import utc_now
from . import limits, showcase
from .details import PHOTO_HOSTS
from .models import TrackerCutout, TrackerItem, TrackerWatch

REPOSITORY, FILE = 'SyedRehanuddin/StockTracker-V2', 'cut-outs.yml'  # Both change here when the repository gets another name.
TRIES = 3
AGAIN_AFTER = timedelta(minutes=1)  # After a crash. GitHub never runs two at once, so nobody works on it any more.
MUCH_LATER = timedelta(days=7)    # After three tries without any answer.
LARGEST, LARGEST_SIDE = 260 * 1024, 1000
AMAZON = re.compile(r'https://(?:m\.media-amazon\.com|images-eu\.ssl-images-amazon\.com)/images/I/([A-Za-z0-9+%-]{8,20})\.(?:[^/]*\.)?(?:jpg|jpeg|png|webp)', re.I)
FLIPKART = re.compile(r'/image/(?:\d+/\d+/|\{@width\}/\{@height\}/)?([\w./-]{8,300}\.(?:jpg|jpeg|png|webp))', re.I)


def source(url):
    """One address for one photo, in its full size. The price services write the same photo in several ways."""
    if not url or len(url) > 2048:
        return None
    if found := AMAZON.fullmatch(url):
        return f'https://m.media-amazon.com/images/I/{found[1]}._SL1500_.jpg'
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.scheme != 'https' or parts.netloc not in PHOTO_HOSTS or 'flixcart' not in parts.netloc:
        return None
    found = FLIPKART.fullmatch(parts.path)
    return found and '..' not in found[1] and f'https://rukminim2.flixcart.com/image/1500/1500/{found[1]}?q=90' or None


def addresses(session, items):
    """{item id: address of its picture}, only where the picture belongs to the photo of today."""
    photos = {item.id: source(item.image_url) for item in items}
    rows = session.execute(select(TrackerCutout.item_id, TrackerCutout.photo, TrackerCutout.code)
                           .where(TrackerCutout.item_id.in_(photos), TrackerCutout.code.is_not(None))).all() if photos else []
    return {item_id: f'/api/tracker/cutouts/{code}.webp' for item_id, photo, code in rows if photo == photos[item_id]}


def waiting(session):
    """Photos of products somebody watches, or of the demo, that have no answer yet. The oldest product comes first."""
    now, watched = utc_now(), select(TrackerWatch.item_id)
    rows = session.execute(select(TrackerItem, TrackerCutout).outerjoin(TrackerCutout, TrackerCutout.item_id == TrackerItem.id)
        .where(TrackerItem.image_url.is_not(None), or_(TrackerItem.id.in_(watched), TrackerItem.asin.in_(showcase.codes())))
        .order_by(TrackerItem.created_at, TrackerItem.id)).all()
    for item, made in rows:
        photo = source(item.image_url)
        same = made is not None and made.photo == photo
        if photo is None or same and (made.code or made.refused
                                     or now - made.asked_at < (AGAIN_AFTER if made.tries < TRIES else MUCH_LATER)):
            continue
        yield item.id, photo, made.tries + 1 if same else 1


def start(scope, client, keys, out=lambda line: None):
    """Ask GitHub to cut out new photos now. True when it will. Without the key, or when this fails, its schedule does it later."""
    key = keys.get('GITHUB_START_KEY')
    if key is None:
        return False
    with scope() as session:
        if next(waiting(session), None) is None or not limits.take(session, f'cutout-starts:{utc_now():%Y-%m-%d}', limits.CUTOUT_STARTS_PER_DAY):
            return False
    try:
        answer = client.post(f'https://api.github.com/repos/{REPOSITORY}/actions/workflows/{FILE}/dispatches', json={'ref': 'main'}, timeout=10,
                                     headers={'Authorization': 'Bearer ' + key, 'Accept': 'application/vnd.github+json', 'User-Agent': 'buyyet'})
        started, why = answer.is_success, answer.status_code
    except Exception as error:  # It must never spoil a price check.
        started, why = False, type(error).__name__
    if not started:
        out(f'GitHub did not start the cut-outs ({why}).')
    return started


def checked(text):
    """The bytes of a WebP picture with a see-through ground, or 422."""
    try:
        data = base64.b64decode(text, validate=True)
        with Image.open(BytesIO(data), formats=['WEBP']) as picture:
            if len(data) > LARGEST or max(picture.size) > LARGEST_SIDE or min(picture.size) < 8 or picture.mode != 'RGBA' or getattr(picture, 'is_animated', False):
                raise ValueError
            picture.load()
    except (ValueError, OSError, binascii.Error):  # Pillow's errors are OSErrors.
        raise AuthFailure(422, 'That is not a cut-out.') from None
    return data
