"""Synthetic notification formatting and strictly disconnected adapter contracts."""
from datetime import UTC,datetime
from decimal import Decimal
from uuid import uuid4
import importlib.util
import pytest


def module():
    assert importlib.util.find_spec('backend.app.notification_delivery.tracking_message') is not None,'Tracking delivery message integration is missing'
    from backend.app.notification_delivery import tracking_message
    return tracking_message


def values(**changes):
    return dict(recipient='fictional@example.invalid',channel='EMAIL',kind='TARGET_PRICE',asin='B0GQTSHLLR',provider='clair',pin='700001',
        previous=Decimal('4400'),current=Decimal('4299'),target=Decimal('4300'),occurred_at=datetime(2026,10,28,tzinfo=UTC),attempt_key=str(uuid4()))|changes


def test_target_message_has_exact_inr_context_time_and_non_delivery_label():
    m=module().render(**values())
    assert 'INR 4,299.00' in m.body and '700001' in m.body and '2026-10-28' in m.body
    assert 'OFFLINE' in m.body and 'not sent' in m.body.lower()
    assert 'fictional@example.invalid' not in repr(m)


@pytest.mark.parametrize('change',[{'kind':'UNKNOWN'},{'kind':'NO_ALERT'},{'current':None},{'current':Decimal('NaN')},
    {'current':Decimal('4299.0000001')},{'recipient':'real@example.com'},{'pin':'110001\nInjected'},{'provider':'amazon-scraper-api','pin':'700001'}])
def test_unverified_missing_or_unsafe_evidence_cannot_be_rendered(change):
    with pytest.raises(ValueError):module().render(**values(**change))


def test_restock_can_omit_price_without_fabricating_one():
    m=module().render(**values(kind='RESTOCK',current=None,previous=None,target=None))
    assert 'Price not available' in m.body and 'INR 0' not in m.body


def test_saved_six_decimal_inr_is_never_rounded():
    assert 'INR 4,299.123456' in module().render(**values(current=Decimal('4299.123456'))).body


def test_insignificant_decimal_zero_scale_cannot_expand_a_message():
    message=module().render(**values(current=Decimal('0E-1000000')))
    assert 'INR 0.00' in message.body and len(message.body)<1000


def test_fake_smtp_adapter_accepts_once_and_never_claims_external_delivery():
    from backend.app.notification_delivery.offline_adapters import FakeReply,FakeSMTP,OfflineSMTP
    fake=FakeSMTP([FakeReply(250)]);adapter=OfflineSMTP(fake);message=module().render(**values())
    assert adapter.submit(message).outcome.value=='ACCEPTED'
    assert adapter.submit(message).externally_delivered is False and fake.calls==1


@pytest.mark.parametrize('code,expected',[(421,'RETRYABLE_FAILURE'),(550,'PERMANENT_FAILURE'),(None,'AMBIGUOUS'),(200,'AMBIGUOUS')])
def test_smtp_rejection_and_timeout_classification(code,expected):
    from backend.app.notification_delivery.offline_adapters import FakeReply,FakeSMTP,OfflineSMTP
    assert OfflineSMTP(FakeSMTP([FakeReply(code)])).submit(module().render(**values())).outcome.value==expected


def test_no_arbitrary_transport_or_insecure_configuration_is_accepted():
    from backend.app.notification_delivery.offline_adapters import FakeSMTP,OfflineSMTP,OfflineConfig
    with pytest.raises(ValueError):OfflineSMTP(object())
    with pytest.raises(ValueError):OfflineConfig(tls_required=False)
    with pytest.raises(ValueError):OfflineConfig(host='smtp.real.example.com')


@pytest.mark.parametrize('status,ok,expected',[(200,True,'TEST_ACCEPTED'),(403,False,'TEST_FAILED'),(429,False,'TEST_FAILED'),(504,None,'TEST_AMBIGUOUS'),(200,None,'TEST_AMBIGUOUS')])
def test_fake_telegram_outcomes(status,ok,expected):
    from backend.app.telegram.contracts import FictionalRecipient
    from backend.app.notification_delivery.offline_adapters import FakeReply,FakeBotAPI,OfflineTelegram
    message=module().render(**values(recipient=FictionalRecipient('TEST_USER_1','TEST_CHAT_1'),channel='TELEGRAM'))
    result=OfflineTelegram(FakeBotAPI([FakeReply(status,ok)])).submit(message)
    assert result.outcome.value==expected and not result.externally_delivered


@pytest.mark.parametrize('counts,allowed',[((0,0,0),True),((4,0,0),True),((4,1,1),False),((5,0,0),False),((0,0,5),False)])
def test_durable_rate_and_concurrency_caps_fail_closed_at_exact_boundary(counts,allowed):
    from types import SimpleNamespace
    from backend.app.notification_delivery.tracking_work import rate_available
    class Session:
        def __init__(self):self.results=iter(counts);self.queries=[]
        def scalar(self,query):self.queries.append(str(query));return next(self.results)
    session=Session()
    assert rate_available(session,SimpleNamespace(tracking_decision_id=uuid4(),channel='EMAIL'),datetime(2026,10,28,tzinfo=UTC)) is allowed
    assert len(session.queries)==3 and all('notification' in q for q in session.queries)
