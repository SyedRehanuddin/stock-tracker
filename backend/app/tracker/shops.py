"""The two shops. A product is known by its shop's own code, and the code alone says which shop it is."""
import re

# Only the code is taken from a link, so whatever else a shop adds to its address does not matter.
AMAZON = re.compile(r'(?<![\w.@/-])(?:https?://)?(?:www\.|m\.)?amazon\.in/(?:[^\s?#]*/)?(?:dp|gp/product|gp/aw/d|clp)/([A-Za-z0-9]{10})(?![A-Za-z0-9])', re.I)
AMAZON_SHORT = re.compile(r'(?<![\w.@/-])(?:https?://)?amzn\.in/(?:d/)?[A-Za-z0-9]{4,20}(?![A-Za-z0-9])', re.I)
FLIPKART = re.compile(r'(?<![\w.@/-])(?:https?://)?(?:www\.|m\.|dl\.)?flipkart\.com/(?:[^\s?#]*/)?p/(itm[a-z0-9]{13})(?![A-Za-z0-9])', re.I)
FLIPKART_SHORT = re.compile(r'(?<![\w.@/-])(?:https?://)?dl\.flipkart\.com/s/', re.I)
VARIANT = re.compile(r'[?&;]pid=([A-Z0-9]{16})(?![A-Z0-9])', re.I)
CODE = re.compile('[A-Z0-9]{10}|itm[a-z0-9]{13}(?:-[A-Z0-9]{16})?')
OURS = re.compile(r'https://www\.(?:amazon\.in/dp/([A-Z0-9]{10})|flipkart\.com/product/p/(itm[a-z0-9]{13})(?:\?pid=([A-Z0-9]{16}))?)(?![A-Za-z0-9])')


def is_flipkart(code):
    return code.startswith('itm')


def flipkart_code(words):
    """Colours and sizes can share one address, each with its own price. "pid" says which one, so it is part of our code."""
    found = FLIPKART.search(words)
    if found is None:
        return None
    chosen = VARIANT.search(re.match(r'\S*', words[found.end():])[0])
    return found[1].lower() + ('-' + chosen[1].upper() if chosen else '')


def pin_checked(code):
    """Whether a service can look up this shop's price for one PIN code. Every rule about PIN codes asks here."""
    return not is_flipkart(code)


def shop(code):
    return 'Flipkart' if is_flipkart(code) else 'Amazon'


def url(code):
    return 'https://www.flipkart.com/product/p/' + code.replace('-', '?pid=') if is_flipkart(code) else f'https://www.amazon.in/dp/{code}'


def code_in(message):
    """The product of a link that url() made."""
    found = OURS.search(message)
    return found and (found[1] or found[2] + ('-' + found[3] if found[3] else ''))
