"""Plain text, fictional recipients and simulated product names only."""
from dataclasses import dataclass
import re
import unicodedata
from .policy import contact_digest


@dataclass(frozen=True,repr=False)
class TestEmailMessage:
    recipient: str
    subject: str
    body: str
    attempt_key: str
    product_name: str


def render_restock(*,recipient: str,product_name: str,attempt_key: str) -> TestEmailMessage:
    try:
        contact_digest(recipient)
        if recipient.rsplit('@',1)[1] != 'example.invalid':raise ValueError()
        if (not isinstance(product_name,str) or not product_name.startswith('[SIMULATED] ')
            or len(product_name)>200 or any(unicodedata.category(c).startswith('C') for c in product_name)
            or '://' in product_name or '@' in product_name):raise ValueError()
        if not isinstance(attempt_key,str) or not re.fullmatch(r'[A-Za-z0-9:-]{1,100}',attempt_key):raise ValueError()
    except (ValueError,TypeError,AttributeError):
        raise ValueError('Only safe fictional local-sink messages are supported.') from None
    return TestEmailMessage(recipient,'[TEST] [SIMULATED] StockTracker V2 restock',
        f'TEST / DEMO ONLY\nSimulated restock observation for {product_name}.\n'
        'This is not real Amazon stock information.\nNo purchase action is recommended.\n',attempt_key,product_name)
