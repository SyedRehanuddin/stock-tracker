"""The products of the demo. The site follows them itself, so visitors see real prices without an account.

They are checked like any other product and take places of PRODUCTS_IN_TOTAL. Nobody gets a message about them.
"""
from threading import Lock
from time import monotonic

from sqlalchemy.dialects.postgresql import insert

from .models import TrackerItem

# In the order the demo shows them. Taking one out stops its checks and keeps its saved prices.
PRODUCTS = (
    'B09XS7JWHH',  # Sony WH-1000XM5 headphones
    'B0DHSBBV6R',  # LEGO Speed Champions Ferrari SF-24
    'B000GAYQJ0',  # Casio Vintage A158W watch
    'B0CX5B4N1N',  # JBL Go 4 speaker, blue
    'B0G2GMN6Y6',  # EvoFox Katana S Mini keyboard
)
# The same product at the other shop, so that the demo can compare one. Both names and prices were read on 24 December 2026.
ALSO_AT = {'B0G2GMN6Y6': 'itm6e0713f41715b-ACCHHYDBRWKWFUFN'}
REMEMBER = 300  # Seconds. Anyone can open the demo, and each look would wake the free database.

_lock = Lock()


def codes():
    return *PRODUCTS, *(ALSO_AT[asin] for asin in PRODUCTS if asin in ALSO_AT)


def keep(session):
    """Make sure they exist. The first scheduled run after an update then reads their first price."""
    if PRODUCTS:
        session.execute(insert(TrackerItem).values([{'asin': asin} for asin in codes()])
                        .on_conflict_do_nothing(index_elements=[TrackerItem.asin]))


def answer(state, read):
    """The last answer, kept in the running site for a few minutes."""
    with _lock:
        kept = getattr(state, 'demo_answer', None)
        if kept is None or monotonic() - kept[0] >= REMEMBER:
            kept = state.demo_answer = (monotonic(), read())
        return kept[1]
