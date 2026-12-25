"""Durable local-delivery policy contracts; no external services."""
from datetime import UTC,datetime,timedelta,timezone
from uuid import uuid4
import pytest


@pytest.mark.parametrize('value',[None,True,False,0,4,301,-1,5.5,'30'])
def test_lease_bounds_are_strict(value):
    from backend.app.notification_delivery.contracts import validate_lease_seconds
    with pytest.raises(ValueError):validate_lease_seconds(value)


def test_token_ticket_is_unpredictable_hashed_and_private():
    from backend.app.notification_delivery.contracts import ClaimTicket,new_claim_token,token_digest
    tokens={new_claim_token() for _ in range(100)}
    assert len(tokens)==100 and all(len(token)==43 for token in tokens)
    token=next(iter(tokens));digest=token_digest(token)
    assert len(digest)==64 and token not in digest
    ticket=ClaimTicket(uuid4(),1,token,datetime.now(UTC)+timedelta(seconds=30))
    assert token not in repr(ticket)
    for bad in ('',token+'!',None):
        with pytest.raises(ValueError):token_digest(bad)


@pytest.mark.parametrize('channel,number,outcome,state,delay,reason',[
    ('EMAIL',1,'ACCEPTED','TEST_ACCEPTED',0,'LOCAL_TEST_ACCEPTED'),
    ('EMAIL',1,'RETRYABLE_FAILURE','RETRY',30,None),
    ('EMAIL',2,'RETRYABLE_FAILURE','RETRY',60,None),
    ('EMAIL',3,'RETRYABLE_FAILURE','FAILED',0,'ATTEMPTS_EXHAUSTED'),
    ('EMAIL',1,'PERMANENT_FAILURE','FAILED',0,'PERMANENT_FAILURE'),
    ('EMAIL',1,'AMBIGUOUS','FAILED',0,'AMBIGUOUS'),
    ('EMAIL',1,'AUTHORIZATION_REVOKED','CANCELED',0,'AUTHORIZATION_REVOKED'),
    ('TELEGRAM',1,'ACCEPTED','TEST_ACCEPTED',0,'LOCAL_TEST_ACCEPTED'),
    ('TELEGRAM',1,'PERMANENT_FAILURE','FAILED',0,'PERMANENT_FAILURE'),
    ('TELEGRAM',1,'AMBIGUOUS','FAILED',0,'AMBIGUOUS'),
])
def test_channel_outcome_policy_is_bounded_conservative(channel,number,outcome,state,delay,reason):
    from backend.app.notification_delivery.contracts import Outcome,next_state
    now=datetime(2026,10,18,tzinfo=UTC)
    assert next_state(channel,Outcome(outcome),number,now)==(state,now+timedelta(seconds=delay),reason)


def test_no_internal_dispatch_or_invalid_attempt_or_naive_clock():
    from backend.app.notification_delivery.contracts import Outcome,next_state,utc_instant
    for channel,number in [('INTERNAL',1),('EMAIL',0),('EMAIL',4),('TELEGRAM',2),('EMAIL',True)]:
        with pytest.raises(ValueError):next_state(channel,Outcome.ACCEPTED,number,datetime.now(UTC))
    with pytest.raises(ValueError):utc_instant(datetime(2026,10,18))
    assert utc_instant(datetime(2026,10,18,tzinfo=timezone(timedelta(hours=2)))).tzinfo==UTC


def test_reliability_schema_is_additive_and_frozen_nine_is_exact():
    from backend.app.database import migrations as m
    from backend.app.database.models import NotificationOutbox,NotificationDeliveryAttempt
    assert m.REVISION=='20261225_0035'
    assert NotificationDeliveryAttempt.__tablename__=='notification_delivery_attempts'
    for name in ('claim_digest','lease_generation','claimed_at','lease_expires_at','dispatch_started_at','active_attempt_id','terminal_reason'):
        assert name in NotificationOutbox.__table__.c
        assert name not in m.metadata_for_revision('20261017_0009').tables['stocktracker.notification_outbox'].c
    assert len(m.REVISION_TABLES['20261017_0009'])==13
    assert len(m.TABLES)==40


def test_frozen_ten_sql_is_literal_additive_and_ledger_update_is_denied():
    from io import StringIO
    from alembic import command
    from alembic.script import ScriptDirectory
    from backend.app.database import migrations as m
    assert ScriptDirectory.from_config(m.alembic_config()).get_heads()==['20261225_0035']
    buffer=StringIO()
    command.upgrade(m.alembic_config(output_buffer=buffer),'20261017_0009:20261017_0010',sql=True)
    sql=buffer.getvalue()
    assert 'CREATE TABLE stocktracker.notification_delivery_attempts' in sql
    assert 'REVOKE UPDATE' in sql and 'notification_delivery_attempts' in sql
    assert all(value not in sql for value in ('POSTCOMPILE','TRUNCATE','DROP TABLE'))
    from backend.app.database.models import NotificationOutbox
    checks={str(c.name):str(c.sqltext) for c in NotificationOutbox.__table__.constraints if hasattr(c,'sqltext')}
    assert 'ck_notification_outbox_delivery_attempt_limit' in checks


@pytest.mark.parametrize('args',[[],['inspect'],['recover','--target','dev','--mode','local-sink','--confirm-fictional-test-data'],
    ['inspect','--target','test','--mode','smtp','--confirm-fictional-test-data'],
    ['run','--target','test','--mode','local-sink','--confirm-fictional-test-data'],
    ['inspect','--target','test','--mode','local-sink'],
    ['recover','--target','test','--mode','local-sink','--confirm-fictional-test-data','--limit','101'],
    ['inspect','--target','test','--mode','local-sink','--confirm-fictional-test-data','--lease-seconds','4'],
    ['retention','--target','test','--mode','local-sink','--confirm-fictional-test-data','--retention-days','0']])
def test_delivery_cli_requires_explicit_guarded_simulation_arguments(args,capsys):
    from backend.app.notification_delivery.cli import main
    with pytest.raises(SystemExit) as caught:main(args)
    assert caught.value.code==2 and 'Traceback' not in capsys.readouterr().err


def test_delivery_cli_redacts_configuration_failure(monkeypatch,capsys):
    from backend.app.notification_delivery import cli
    def failed(*args,**kwargs):raise RuntimeError('FICTIONAL_PRIVATE_TOKEN_CONTACT_URL')
    monkeypatch.setattr(cli,'operator_target',failed)
    assert cli.main(['inspect','--target','test','--mode','local-sink','--confirm-fictional-test-data'])==1
    captured=capsys.readouterr()
    assert 'FICTIONAL_PRIVATE' not in captured.out+captured.err
