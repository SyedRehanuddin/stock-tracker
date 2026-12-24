"""Typed transport boundary with exactly one executable, network-free test adapter."""
from collections import OrderedDict,deque
from dataclasses import dataclass,field
from enum import StrEnum
from typing import Protocol
from .template import TestEmailMessage,render_restock


class TransportOutcome(StrEnum):
    ACCEPTED='ACCEPTED'
    RETRYABLE_FAILURE='RETRYABLE_FAILURE'
    PERMANENT_FAILURE='PERMANENT_FAILURE'
    AMBIGUOUS='AMBIGUOUS'


@dataclass(frozen=True)
class TransportResult:
    outcome: TransportOutcome
    externally_delivered: bool=field(default=False,init=False)

    def __post_init__(self):
        if not isinstance(self.outcome,TransportOutcome):raise ValueError('Invalid test transport outcome.')


class EmailTransport(Protocol):
    def submit(self,message: TestEmailMessage) -> TransportResult: ...


class LocalEmailSink:
    def __init__(self,outcomes=(TransportOutcome.ACCEPTED,),*,capacity=100):
        if type(capacity) is not int or not 1 <= capacity <= 1000:raise ValueError('Sink capacity must be 1 to 1000.')
        self._outcomes=deque(outcomes)
        if not self._outcomes or not all(isinstance(o,TransportOutcome) for o in self._outcomes):
            raise ValueError('Explicit typed local outcomes are required.')
        self._capacity=capacity;self._items=OrderedDict()

    @property
    def messages(self):return tuple(message for message,_ in self._items.values())

    def __repr__(self):return f'LocalEmailSink(captured_count={len(self._items)})'

    def submit(self,message: TestEmailMessage) -> TransportResult:
        if type(message) is not TestEmailMessage:raise ValueError('A safe local test message is required.')
        # Validate even manually constructed messages; never accept arbitrary headers/body.
        safe=render_restock(recipient=message.recipient,product_name=message.product_name,attempt_key=message.attempt_key)
        if message != safe:raise ValueError('A safe local test message is required.')
        if message.attempt_key in self._items:
            previous,result=self._items[message.attempt_key]
            if previous != message:raise ValueError('A test attempt identity cannot change message.')
            return result
        outcome=self._outcomes.popleft() if len(self._outcomes)>1 else self._outcomes[0]
        result=TransportResult(outcome);self._items[message.attempt_key]=(message,result)
        while len(self._items)>self._capacity:self._items.popitem(last=False)
        return result
