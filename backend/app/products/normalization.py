"""Parse untrusted Amazon India identity text locally; never resolve or fetch URLs."""
import re
from urllib.parse import parse_qsl, unquote, urlsplit

from ..providers.models import ProductIdentity
from .schemas import NormalizedProductIdentity

MAX_INPUT_LENGTH = 2048
_ASIN = re.compile(r'[A-Za-z0-9]{10}')
_TITLE_ASIN = re.compile(r'(?<![A-Za-z0-9])[A-Za-z0-9]{10}(?![A-Za-z0-9])')
_HOSTS = frozenset({'amazon.in', 'www.amazon.in', 'm.amazon.in'})
_TRACKING_KEYS = frozenset({'tag', 'ref', 'ref_', 'linkCode', 'linkId', 'camp',
    'creative', 'utm_source', 'utm_medium', 'utm_campaign', 'utm_term', 'utm_content'})
_DIRECT_PATH = re.compile(r'/(?:(?P<title>[A-Za-z0-9][A-Za-z0-9._~-]*)/)?dp/'
    r'(?P<asin>[A-Za-z0-9]{10})(?:/ref=[A-Za-z0-9_-]+)?/?')
_ALTERNATE_PATH = re.compile(r'/gp/(?:product|aw/d)/(?P<asin>[A-Za-z0-9]{10})'
    r'(?:/ref=[A-Za-z0-9_-]+)?/?')
_BAD_PERCENT = re.compile(r'%(?![A-Fa-f0-9]{2})')
_METADATA = re.compile(r"[A-Za-z0-9._~!$&'()*+,=/ ?-]*")


class NormalizationError(ValueError):
    """Static rejection; contains no submitted input or parser/driver details."""

    def __init__(self):
        super().__init__('Unsupported Amazon India product input.')


def _metadata_text(value: str) -> None:
    # No URL nesting, recursive escaping, controls, Unicode or backslash ambiguity.
    if len(value) > 256 or not _METADATA.fullmatch(value) or '//' in value:
        raise ValueError()


def _url_asin(value: str) -> str:
    if ' ' in value or '\\' in value:
        raise ValueError()
    url = urlsplit(value)
    host = url.hostname
    # Comparing the entire parsed authority also excludes userinfo, any port and a dot.
    if url.scheme != 'https' or host not in _HOSTS or url.netloc.lower() != host:
        raise ValueError()
    # Reject all escaped paths, including encoded/double-encoded separators and ASINs.
    if '%' in url.path:
        raise ValueError()
    match = _DIRECT_PATH.fullmatch(url.path)
    if match:
        title = match['title']
        if title and (_TITLE_ASIN.search(title) or title.lower() in {'dp', 'gp', 's', 'b', 'ap'}):
            raise ValueError()
    else:
        match = _ALTERNATE_PATH.fullmatch(url.path)
    if match is None:
        raise ValueError()
    if _BAD_PERCENT.search(url.query) or _BAD_PERCENT.search(url.fragment):
        raise ValueError()
    # Keys stay literal; accepting escaped keys could conceal selectors in future callers.
    if any('%' in pair.partition('=')[0] for pair in url.query.split('&')):
        raise ValueError()
    pairs = parse_qsl(url.query, keep_blank_values=True, strict_parsing=True,
        encoding='utf-8', errors='strict', max_num_fields=16)
    seen = set()
    for key, metadata in pairs:
        if key not in _TRACKING_KEYS or key in seen:
            raise ValueError()
        seen.add(key)
        _metadata_text(metadata)
    _metadata_text(unquote(url.fragment, encoding='utf-8', errors='strict'))
    return match['asin'].upper()


def normalize_amazon_in_product(value: str) -> NormalizedProductIdentity:
    """Return syntax evidence only. OfferContext is never inferred from URL metadata."""
    if not isinstance(value, str) or not 1 <= len(value) <= MAX_INPUT_LENGTH:
        raise NormalizationError()
    if any(not 32 <= ord(c) <= 126 for c in value):
        raise NormalizationError()
    value = value.strip(' ')
    if _ASIN.fullmatch(value):
        asin, input_type = value.upper(), 'asin'
    else:
        try:
            asin, input_type = _url_asin(value), 'url'
        except (ValueError, UnicodeError):
            raise NormalizationError() from None
    return NormalizedProductIdentity(ProductIdentity('amazon-in', asin),
        'https://www.amazon.in/dp/' + asin, input_type)
