"""Offline contracts; all recipient identifiers are explicitly fictional."""
from datetime import UTC,datetime
from uuid import uuid4
import pytest


@pytest.mark.parametrize('value',[True,False,0,-1,2**52,1.5,'1','-1','01',None])
def test_numeric_identity_rejects_ambiguous_or_invalid_input(value):
    from backend.app.telegram.contracts import TelegramUserId,PrivateChatId
    for cls in (TelegramUserId,PrivateChatId):
        with pytest.raises(ValueError):cls(value)


def test_distinct_positive_typed_identities_and_reserved_test_recipient():
    from backend.app.telegram.contracts import TelegramUserId,PrivateChatId,FictionalRecipient
    assert TelegramUserId(2**52-1).value==2**52-1
    assert TelegramUserId(1)!=PrivateChatId(1)
    recipient=FictionalRecipient('TEST_USER_7','TEST_CHAT_9')
    assert 'TEST_CHAT' not in repr(recipient)
    for user,chat in [('7','9'),('TEST_USER_0','TEST_CHAT_9'),('TEST_USER_7','TEST_CHAT_-9'),('TEST_USER_7','TEST_CHAT_4503599627370496')]:
        with pytest.raises(ValueError):FictionalRecipient(user,chat)


def test_challenge_has_entropy_digest_only_and_constant_format():
    from backend.app.telegram.contracts import new_challenge,challenge_digest
    a,b=new_challenge(),new_challenge()
    assert len(a)==43 and a!=b and len(challenge_digest(a))==64
    assert a not in challenge_digest(a)
    for bad in ('',a+'x','bad?secret','a'*42):
        with pytest.raises(ValueError):challenge_digest(bad)


def test_safe_plain_test_message_and_bounded_sink(monkeypatch):
    import socket,smtplib,urllib.request,http.client
    from backend.app.telegram.contracts import FictionalRecipient
    from backend.app.telegram.transport import LocalTelegramSink,TestOutcome,render_restock
    def denied(*a,**k):raise AssertionError('Forbidden outbound I/O')
    for obj,name in [(socket,'getaddrinfo'),(socket,'create_connection'),(socket.socket,'connect'),
                     (urllib.request,'urlopen'),(http.client.HTTPConnection,'connect'),(smtplib,'SMTP')]:
        monkeypatch.setattr(obj,name,denied)
    monkeypatch.setenv('TELEGRAM_BOT_TOKEN','FICTIONAL_IGNORED_VALUE')
    recipient=FictionalRecipient('TEST_USER_7','TEST_CHAT_9')
    sink=LocalTelegramSink((TestOutcome.TEST_ACCEPTED,),capacity=1)
    message=render_restock(recipient,'[SIMULATED] Orbit Gaming Mouse','fictional:1')
    result=sink.submit(message)
    assert result.outcome==TestOutcome.TEST_ACCEPTED and result.externally_delivered is False
    assert sink.submit(message)==result and len(sink.messages)==1
    assert 'TEST_CHAT' not in repr(message)+repr(sink)
    assert 'TEST / DEMO' in message.body and 'not a live Amazon' in message.body
    assert 'http' not in message.body and message.parse_mode is None
    sink.submit(render_restock(recipient,'[SIMULATED] Orbit Gaming Mouse','fictional:2'))
    assert len(sink.messages)==1


@pytest.mark.parametrize('name',['Real product','[SIMULATED] bad\nname','[SIMULATED] https://private.invalid',
                                '[SIMULATED] @username','[SIMULATED] bad\u200bname'])
def test_message_rejects_untrusted_text(name):
    from backend.app.telegram.contracts import FictionalRecipient
    from backend.app.telegram.transport import render_restock
    with pytest.raises(ValueError) as caught:render_restock(FictionalRecipient('TEST_USER_1','TEST_CHAT_2'),name,'fictional:1')
    assert name not in str(caught.value)


def test_schema_nine_and_frozen_eight():
    from backend.app.database import migrations as m
    from alembic import command
    from io import StringIO
    assert m.REVISION=='20261224_0033'
    old=m.metadata_for_revision('20261017_0008')
    assert len(old.tables)==11 and 'telegram_binding_id' not in old.tables['stocktracker.notification_outbox'].c
    current=m.metadata_for_revision(m.REVISION)
    assert len(current.tables)==40
    assert len(m.metadata_for_revision('20261017_0009').tables)==13
    buffer=StringIO();command.upgrade(m.alembic_config(output_buffer=buffer),'20261017_0008:20261017_0009',sql=True)
    sql=buffer.getvalue()
    assert 'CREATE TABLE stocktracker.telegram_bindings' in sql
    assert 'CREATE TABLE stocktracker.telegram_link_challenges' in sql
    assert 'POSTCOMPILE' not in sql and 'TRUNCATE' not in sql


def test_no_public_confirmation_or_anonymous_link_operations():
    from fastapi.testclient import TestClient
    from backend.app.main import create_app
    with TestClient(create_app()) as client:
        for method,path in [('post','link/start'),('get','link/status'),('post','link/revoke'),('post','consent')]:
            response=getattr(client,method)('/api/telegram/'+path)
            assert response.status_code==401
            assert response.headers['cache-control']=='no-store'
        assert client.post('/api/telegram/link/confirm',json={'verified':True,'chat_id':'TEST_CHAT_1'}).status_code==404


def test_fake_proof_and_non_test_targets_are_rejected_before_engine_creation(monkeypatch):
    from backend.app.database.safety import Target
    from backend.app.database.config import DatabaseSettings
    from backend.app.telegram import proof,processor
    from backend.app.telegram.transport import LocalTelegramSink
    def target(name):
        db='stocktracker_v2_test' if name=='test' else 'stocktracker_v2'
        return Target(DatabaseSettings.from_url('postgresql+psycopg://stocktracker_app:FICTIONAL@localhost/'+db),db,'stocktracker_app',name,'application')
    def denied(*a,**k):raise AssertionError('Must reject before creating any engine')
    monkeypatch.setattr(proof,'build_engine',denied);monkeypatch.setattr(processor,'build_engine',denied)
    with pytest.raises(proof.TestProofError):proof.IsolatedTestUpdateSource(target('dev'))
    source=proof.IsolatedTestUpdateSource(target('test'))
    from backend.app.telegram.contracts import FictionalRecipient,new_challenge
    issued=source.issue(account_id=uuid4(),challenge=new_challenge(),recipient=FictionalRecipient('TEST_USER_1','TEST_CHAT_2'))
    assert issued.provenance=='TEST_ONLY' and 'TEST_CHAT_' not in repr(issued)
    for fake in ({'verified':True},object(),None):
        with pytest.raises(proof.TestProofError):source.consume(fake)
    for selected,sink in [(target('dev'),LocalTelegramSink()),(target('test'),object())]:
        with pytest.raises(processor.TelegramProcessingError):processor.LocalTelegramProcessor(selected,sink).run()


@pytest.mark.parametrize('capacity',[0,-1,True,1001,'100'])
def test_sink_capacity_is_strictly_bounded(capacity):
    from backend.app.telegram.transport import LocalTelegramSink
    with pytest.raises(ValueError):LocalTelegramSink(capacity=capacity)


@pytest.mark.parametrize('outcome',['TEST_ACCEPTED','DELIVERED',True,None])
def test_sink_rejects_untyped_or_external_outcomes(outcome):
    from backend.app.telegram.transport import LocalTelegramSink
    with pytest.raises(ValueError):LocalTelegramSink((outcome,))


@pytest.mark.parametrize('mode',['proof','processor'])
def test_private_engine_cleanup_failures_are_sanitized(mode,monkeypatch):
    from contextlib import nullcontext
    from backend.app.database.safety import Target
    from backend.app.database.config import DatabaseSettings
    from backend.app.telegram import proof,processor
    from backend.app.telegram.contracts import FictionalRecipient,new_challenge
    from backend.app.telegram.transport import LocalTelegramSink
    target=Target(DatabaseSettings.from_url('postgresql+psycopg://stocktracker_app:FICTIONAL@localhost/stocktracker_v2_test'),
        'stocktracker_v2_test','stocktracker_app','test','application')
    class FakeConnection:
        info={}
        def execute(self,*args,**kwargs):return None
    class FakeEngine:
        def begin(self):return nullcontext(FakeConnection())
        def dispose(self):raise RuntimeError('FICTIONAL_PRIVATE_DISPOSE')
    module=proof if mode=='proof' else processor
    monkeypatch.setattr(module,'build_engine',lambda *a:FakeEngine())
    monkeypatch.setattr(module,'assert_permissions',lambda *a:None)
    monkeypatch.setattr(module,'build_session_factory',lambda c:c)
    monkeypatch.setattr(module,'session_scope',lambda c:nullcontext(c))
    if mode=='proof':
        monkeypatch.setattr(proof,'consume_in_session',lambda *a:'TEST_ONLY_LINKED')
        source=proof.IsolatedTestUpdateSource(target)
        update=source.issue(account_id=uuid4(),challenge=new_challenge(),recipient=FictionalRecipient('TEST_USER_1','TEST_CHAT_2'))
        call=lambda:source.consume(update);error=proof.TestProofError
    else:
        # Day 16 cleanup belongs to each short lease transaction, not the whole runner.
        from backend.app.notification_delivery import service as delivery_service
        from datetime import UTC,datetime
        monkeypatch.setattr(delivery_service,'assert_permissions',lambda *a:None)
        monkeypatch.setattr(delivery_service,'build_session_factory',lambda c:c)
        monkeypatch.setattr(delivery_service,'session_scope',lambda c:nullcontext(c))
        monkeypatch.setattr(delivery_service.LeaseService,'snapshots',staticmethod(lambda *a,**kw:[]))
        monkeypatch.setattr(delivery_service.LeaseService,'now',lambda *a:datetime.now(UTC))
        call=lambda:processor.LocalTelegramProcessor(target,LocalTelegramSink()).run();error=processor.TelegramProcessingError
    with pytest.raises(error) as caught:call()
    assert 'FICTIONAL_PRIVATE' not in str(caught.value)
