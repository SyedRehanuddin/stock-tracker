"""Only fictional contacts and simulated stock evidence; no SMTP or real mail."""
from datetime import UTC, datetime, timedelta
from itertools import product
from uuid import UUID
import pytest

NOW = datetime(2030, 1, 1, tzinfo=UTC)
AUTH = UUID('00000000-0000-4000-8000-000000000013')


@pytest.mark.parametrize('verified,consented,email_enabled', list(product([False, True], repeat=3)))
def test_email_permission_needs_separate_verification_consent_and_preference(verified, consented, email_enabled):
    from backend.app.email_delivery.policy import contact_digest, email_allowed
    assert email_allowed(email='fictional@example.invalid',
        verified_digest=contact_digest('fictional@example.invalid') if verified else None,
        verified_at=NOW-timedelta(hours=2) if verified else None,
        consented_at=NOW-timedelta(hours=1) if consented else None,
        authorization_id=AUTH if consented else None, email_enabled=email_enabled, now=NOW
    ) is (verified and consented and email_enabled)


def test_changed_contact_and_future_or_missing_evidence_never_authorize_email():
    from backend.app.email_delivery.policy import contact_digest, email_allowed
    args=dict(email='fictional@example.invalid',verified_digest=contact_digest('fictional@example.invalid'),
        verified_at=NOW-timedelta(hours=2),consented_at=NOW-timedelta(hours=1),authorization_id=AUTH,email_enabled=True,now=NOW)
    assert email_allowed(**args)
    for change in ({'email':'changed@example.invalid'},{'authorization_id':None},
        {'consented_at':NOW+timedelta(seconds=1)},{'consented_at':NOW-timedelta(hours=3)},
        {'verified_at':NOW+timedelta(seconds=1)},{'email_enabled':None}):
        assert email_allowed(**(args|change)) is False


@pytest.mark.parametrize('number,state,delay', [(1,'RETRY',30),(2,'RETRY',60),(3,'FAILED',0)])
def test_retry_budget_and_due_time_are_bounded(number,state,delay):
    from backend.app.email_delivery.policy import after_attempt
    assert after_attempt('RETRYABLE_FAILURE',number,NOW)==(state,NOW+timedelta(seconds=delay))


def test_sink_acceptance_is_explicitly_not_external_delivery():
    from backend.app.email_delivery.template import render_restock
    from backend.app.email_delivery.transport import LocalEmailSink, TransportOutcome
    message=render_restock(recipient='fictional@example.invalid',product_name='[SIMULATED] Orbit Gaming Mouse',attempt_key='fictional-job:1')
    sink=LocalEmailSink()
    assert sink.submit(message).outcome==TransportOutcome.ACCEPTED
    assert sink.submit(message).externally_delivered is False
    assert len(sink.messages)==1
    assert message.recipient not in repr(message) and message.recipient not in repr(sink)
    assert 'StockTracker V2' in message.subject and '[TEST]' in message.subject
    assert 'simulated' in message.body.lower() and 'not real Amazon' in message.body
    assert 'Orbit Gaming Mouse' in message.body and 'http' not in message.body and 'price' not in message.body.lower()


@pytest.mark.parametrize('recipient',['fictional-outside-sink@example.com','bad\r\nBcc: other@example.invalid','a@localhost','a@example.invalid\x00'])
def test_sink_template_refuses_real_or_injected_contact_addresses(recipient):
    from backend.app.email_delivery.template import render_restock
    with pytest.raises(ValueError) as caught:
        render_restock(recipient=recipient,product_name='[SIMULATED] Test',attempt_key='fictional:1')
    assert recipient not in str(caught.value)


@pytest.mark.parametrize('name',['Test without simulation','[SIMULATED] bad\r\nSubject: Injected',
    '[SIMULATED] https://private.example','[SIMULATED] other@example.invalid','[SIMULATED] bad\u200bname'])
def test_template_rejects_unsafe_product_text_without_echo(name):
    from backend.app.email_delivery.template import render_restock
    with pytest.raises(ValueError) as caught:
        render_restock(recipient='fictional@example.invalid',product_name=name,attempt_key='fictional:1')
    assert name not in str(caught.value)


def test_sink_is_bounded_idempotent_and_captures_plain_text_not_active_html():
    from dataclasses import replace
    from backend.app.email_delivery.template import render_restock
    from backend.app.email_delivery.transport import LocalEmailSink,TransportOutcome
    sink=LocalEmailSink((TransportOutcome.RETRYABLE_FAILURE,TransportOutcome.PERMANENT_FAILURE,TransportOutcome.ACCEPTED),capacity=2)
    first=render_restock(recipient='fictional@example.invalid',product_name='[SIMULATED] <b>Fictional</b>',attempt_key='fictional:1')
    assert sink.submit(first).outcome==TransportOutcome.RETRYABLE_FAILURE
    assert sink.submit(first).outcome==TransportOutcome.RETRYABLE_FAILURE
    second=replace(first,attempt_key='fictional:2')
    assert sink.submit(second).outcome==TransportOutcome.PERMANENT_FAILURE
    assert sink.submit(replace(first,attempt_key='fictional:3')).outcome==TransportOutcome.ACCEPTED
    assert len(sink.messages)==2 and first not in sink.messages
    with pytest.raises(ValueError):sink.submit(replace(second,body='Forged arbitrary message'))
    assert '<b>Fictional</b>' in first.body and first.recipient not in first.body


@pytest.mark.parametrize('outcome',['PERMANENT_FAILURE','AMBIGUOUS','ACCEPTED'])
def test_terminal_test_results_never_enter_retry_or_delivered_states(outcome):
    from backend.app.email_delivery.policy import after_attempt
    state,due=after_attempt(outcome,1,NOW)
    assert state==('TEST_ACCEPTED' if outcome=='ACCEPTED' else 'FAILED')
    assert due==NOW and state!='DELIVERED'


def test_sink_has_no_smtp_network_dns_or_environment_selected_transport(monkeypatch):
    import socket,smtplib,urllib.request,http.client
    from backend.app.email_delivery.template import render_restock
    from backend.app.email_delivery.transport import LocalEmailSink
    def denied(*args,**kwargs):raise AssertionError('Forbidden outbound email I/O')
    for obj,name in [(socket,'getaddrinfo'),(socket,'create_connection'),(socket.socket,'connect'),
        (smtplib,'SMTP'),(smtplib,'SMTP_SSL'),(urllib.request,'urlopen'),(http.client.HTTPConnection,'connect')]:
        monkeypatch.setattr(obj,name,denied)
    monkeypatch.setenv('SMTP_HOST','must-never-resolve.invalid')
    message=render_restock(recipient='fictional@example.invalid',product_name='[SIMULATED] Test',attempt_key='fictional:1')
    assert LocalEmailSink().submit(message).externally_delivered is False


def test_processor_refuses_development_and_other_transports_before_connections(monkeypatch):
    from backend.app.email_delivery import processor
    from backend.app.email_delivery.transport import LocalEmailSink
    from backend.app.database.safety import Target
    from backend.app.database.config import DatabaseSettings
    def target(name):
        db='stocktracker_v2_test' if name=='test' else 'stocktracker_v2'
        return Target(DatabaseSettings.from_url('postgresql+psycopg://stocktracker_app:FICTIONAL@localhost/'+db),db,'stocktracker_app',name,'application')
    def denied(*args,**kwargs):raise AssertionError('Guard failed before connection')
    monkeypatch.setattr(processor,'build_engine',denied)
    for selected,sink in [(target('dev'),LocalEmailSink()),(target('test'),object())]:
        with pytest.raises(processor.EmailProcessingError):processor.LocalEmailProcessor(selected,sink).run()


@pytest.mark.parametrize('args',[[],['--target','dev','--mode','local-sink','--confirm-fictional-test-data'],
    ['--target','test','--mode','smtp','--confirm-fictional-test-data'],
    ['--target','test','--mode','local-sink'],
    ['--target','test','--mode','local-sink','--confirm-fictional-test-data','--limit','101']])
def test_cli_requires_explicit_test_target_local_mode_and_acknowledgment(args,capsys):
    from backend.app.email_delivery.cli import main
    with pytest.raises(SystemExit) as caught:main(args)
    assert caught.value.code==2 and 'dev' not in capsys.readouterr().err


def test_cli_sanitizes_unexpected_configuration_failure(monkeypatch,capsys):
    from backend.app.email_delivery import cli
    def fail(*args,**kwargs):raise ValueError('FICTIONAL_PRIVATE_PASSWORD_ADDRESS')
    monkeypatch.setattr(cli,'operator_target',fail)
    assert cli.main(['--target','test','--mode','local-sink','--confirm-fictional-test-data'])==1
    output=capsys.readouterr()
    assert 'FICTIONAL_PRIVATE' not in output.err+output.out and 'Traceback' not in output.err
