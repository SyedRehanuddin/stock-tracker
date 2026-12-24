"""The two shops. A product is known by its shop's own code, and the code alone says which shop it is."""
import re

# Only the code is taken from a link, so whatever else a shop adds to its address does not matter.
AMAZON = re.compile(r'(?<![\w.@/-])(?:https?://)?(?:www\.|m\.)?amazon\.in/(?:[^\s?#]*/)?(?:dp|gp/product|gp/aw/d)/([A-Za-z0-9]{10})(?![A-Za-z0-9])', re.I)
AMAZON_SHORT = re.compile(r'(?<![\w.@/-])(?:https?://)?amzn\.in/(?:d/)?[A-Za-z0-9]{4,20}(?![A-Za-z0-9])', re.I)
FLIPKART = re.compile(r'(?<![\w.@/-])(?:https?://)?(?:www\.|m\.|dl\.)?flipkart\.com/(?:[^\s?#]*/)?p/(itm[a-z0-9]{13})(?![A-Za-z0-9])', re.I)
FLIPKART_SHORT = re.compile(r'(?<![\w.@/-])(?:https?://)?dl\.flipkart\.com/s/', re.I)
CODE = re.compile('[A-Z0-9]{10}|itm[a-z0-9]{13}')
OURS = re.compile(r'https://www\.(?:amazon\.in/dp/([A-Z0-9]{10})|flipkart\.com/product/p/(itm[a-z0-9]{13}))(?![A-Za-z0-9])')


def is_flipkart(code):
    return code.startswith('itm')


def shop(code):
    return 'Flipkart' if is_flipkart(code) else 'Amazon'


def url(code):
    return f'https://www.flipkart.com/product/p/{code}' if is_flipkart(code) else f'https://www.amazon.in/dp/{code}'


def code_in(message):
    """The product of a link that url() made."""
    found = OURS.search(message)
    return found and (found[1] or found[2])
