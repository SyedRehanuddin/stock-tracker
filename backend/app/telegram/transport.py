"""Network-free plain-text Telegram test boundary; no Bot API adapter exists."""
from collections import OrderedDict,deque
from dataclasses import dataclass,field
from enum import StrEnum
from typing import Protocol
import re
import unicodedata
from .contracts import FictionalRecipient


class TestOutcome(StrEnum):
    __test__=False
    TEST_ACCEPTED='TEST_ACCEPTED'
    TEST_FAILED='TEST_FAILED'
    TEST_AMBIGUOUS='TEST_AMBIGUOUS'


@dataclass(frozen=True)
class TestResult:
    __test__=False
    outcome: TestOutcome
    externally_delivered: bool=field(default=False,init=False)
    def __post_init__(self):
        if type(self.outcome) is not TestOutcome:raise ValueError('Invalid local test outcome.')


@dataclass(frozen=True,repr=False)
class TelegramTestMessage:
    recipient: FictionalRecipient
    product_name: str
    attempt_key: str
    body: str
    parse_mode: None=None


def render_restock(recipient,product_name,attempt_key):
    if (type(recipient) is not FictionalRecipient or not isinstance(product_name,str)
        or not product_name.startswith('[SIMULATED] ') or len(product_name)>200
        or any(unicodedata.category(c).startswith('C') for c in product_name)
        or '://' in product_name or '@' in product_name
        or not isinstance(attempt_key,str) or not re.fullmatch(r'[A-Za-z0-9:-]{1,100}',attempt_key)):
        raise ValueError('Only safe fictional Telegram test messages are supported.')
    return TelegramTestMessage(recipient,product_name,attempt_key,
        'StockTracker V2 — TEST / DEMO SIMULATED Restock\n'+product_name+
        '\nAvailability changed from UNAVAILABLE to AVAILABLE in fictional test data.\n'
        'This is a demonstration, not a live Amazon stock alert.\n')


class TelegramTransport(Protocol):
    def submit(self,message: TelegramTestMessage) -> TestResult: ...


class LocalTelegramSink:
    def __init__(self,outcomes=(TestOutcome.TEST_ACCEPTED,),*,capacity=100):
        if type(capacity) is not int or not 1<=capacity<=1000:raise ValueError('Invalid local sink capacity.')
        self._outcomes=deque(outcomes)
        if not self._outcomes or not all(type(o) is TestOutcome for o in self._outcomes):
            raise ValueError('Typed local test outcomes required.')
        self._capacity=capacity;self._items=OrderedDict()
    def __repr__(self):return f'LocalTelegramSink(captured_count={len(self._items)})'
    @property
    def messages(self):return tuple(m for m,r in self._items.values())
    def submit(self,message):
        if type(message) is not TelegramTestMessage:raise ValueError('Invalid local test message.')
        safe=render_restock(message.recipient,message.product_name,message.attempt_key)
        if message!=safe:raise ValueError('Invalid local test message.')
        if message.attempt_key in self._items:
            old,result=self._items[message.attempt_key]
            if old!=message:raise ValueError('A test identity cannot change message.')
            return result
        outcome=self._outcomes.popleft() if len(self._outcomes)>1 else self._outcomes[0]
        result=TestResult(outcome);self._items[message.attempt_key]=(message,result)
        while len(self._items)>self._capacity:self._items.popitem(last=False)
        return result
