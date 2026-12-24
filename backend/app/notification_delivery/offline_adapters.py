"""Injected protocol-shaped fixtures only. No SMTP socket, Bot client, key source or native sender."""
from collections import deque
from dataclasses import dataclass
from decimal import Decimal
from ..email_delivery.transport import TransportResult,TransportOutcome
from ..telegram.transport import TestResult,TestOutcome
from .tracking_message import validate


@dataclass(frozen=True)
class OfflineConfig:
    host:str='smtp.example.invalid'
    port:int=465
    tls_required:bool=True
    timeout_seconds:int=5
    max_message_bytes:int=4096
    def __post_init__(self):
        if (self.host!='smtp.example.invalid' or self.port!=465 or self.tls_required is not True
                or type(self.timeout_seconds) is not int or not 1<=self.timeout_seconds<=10
                or type(self.max_message_bytes) is not int or not 512<=self.max_message_bytes<=4096):
            raise ValueError('Bounded TLS-only fictional transport configuration required')


@dataclass(frozen=True)
class FakeReply:
    status:int|None
    ok:bool|None=None
    elapsed_seconds:Decimal=Decimal(0)
    def __post_init__(self):
        if type(self.elapsed_seconds) is not Decimal or not self.elapsed_seconds.is_finite() or not 0<=self.elapsed_seconds<=300:
            raise ValueError('Bounded synthetic elapsed time required')


class FakeSMTP:
    def __init__(self,replies):
        replies=tuple(replies)
        if not 1<=len(replies)<=10 or any(type(r) is not FakeReply for r in replies):raise ValueError('Explicit synthetic replies required')
        self._replies=deque(replies);self.calls=0
    def exchange(self,message):
        self.calls+=1
        return self._replies.popleft() if len(self._replies)>1 else self._replies[0]
    def __repr__(self):return f'FakeSMTP(calls={self.calls})'


class FakeBotAPI(FakeSMTP):
    def __repr__(self):return f'FakeBotAPI(calls={self.calls})'


class OfflineSMTP:
    def __init__(self,transport,config=OfflineConfig()):
        if type(transport) is not FakeSMTP or type(config) is not OfflineConfig:raise ValueError('Exact fake SMTP required; native execution disabled')
        self._transport=transport;self._config=config;self._seen={}
    def __repr__(self):return f'OfflineSMTP(captured_count={len(self._seen)})'
    def submit(self,message):
        validate(message)
        if message.channel!='EMAIL':raise ValueError('Channel mismatch')
        if message.attempt_key in self._seen:
            prior,result=self._seen[message.attempt_key]
            if prior!=message:raise ValueError('Attempt payload changed')
            return result
        if len(self._seen)>=100 or len(message.body.encode('utf-8'))>self._config.max_message_bytes:
            return TransportResult(TransportOutcome.PERMANENT_FAILURE)
        reply=self._transport.exchange(message)
        if reply.elapsed_seconds>=self._config.timeout_seconds or type(reply.status) is not int:outcome=TransportOutcome.AMBIGUOUS
        elif reply.status==250:outcome=TransportOutcome.ACCEPTED
        elif 400<=reply.status<=499:outcome=TransportOutcome.RETRYABLE_FAILURE
        elif 500<=reply.status<=599:outcome=TransportOutcome.PERMANENT_FAILURE
        else:outcome=TransportOutcome.AMBIGUOUS
        result=TransportResult(outcome);self._seen[message.attempt_key]=(message,result);return result


class OfflineTelegram:
    def __init__(self,transport,config=OfflineConfig()):
        if type(transport) is not FakeBotAPI or type(config) is not OfflineConfig:raise ValueError('Exact fake Bot API required; native execution disabled')
        self._transport=transport;self._config=config;self._seen={}
    def __repr__(self):return f'OfflineTelegram(captured_count={len(self._seen)})'
    def submit(self,message):
        validate(message)
        if message.channel!='TELEGRAM':raise ValueError('Channel mismatch')
        if message.attempt_key in self._seen:
            prior,result=self._seen[message.attempt_key]
            if prior!=message:raise ValueError('Attempt payload changed')
            return result
        if len(self._seen)>=100 or len(message.body.encode('utf-8'))>self._config.max_message_bytes:return TestResult(TestOutcome.TEST_FAILED)
        reply=self._transport.exchange(message)
        if reply.elapsed_seconds>=self._config.timeout_seconds or type(reply.status) is not int:outcome=TestOutcome.TEST_AMBIGUOUS
        elif reply.status==200 and reply.ok is True:outcome=TestOutcome.TEST_ACCEPTED
        elif reply.status in {400,401,403,404,429} or reply.status==200 and reply.ok is False:outcome=TestOutcome.TEST_FAILED
        else:outcome=TestOutcome.TEST_AMBIGUOUS
        result=TestResult(outcome);self._seen[message.attempt_key]=(message,result);return result
