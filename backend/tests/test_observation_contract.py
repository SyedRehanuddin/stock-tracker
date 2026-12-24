"""Original mock execution, safe cursors and explicit operator targets."""
from datetime import UTC,datetime
from decimal import Decimal
from uuid import uuid4
import pytest
from backend.app.providers.models import Availability,ErrorCode,OfferContext,ProductIdentity
from backend.app.watchlist.catalog import resolve


def test_existing_scripts_advance_by_committed_sequence_and_repeat_final_step():
    from backend.app.observations.mock import execute_fixture
    now=datetime(2026,10,17,12,tzinfo=UTC)
    fixture=resolve(ProductIdentity('mock','SIM-ORBIT-MOUSE'),OfferContext())
    results=[execute_fixture(fixture,n,clock=lambda:now) for n in range(1,6)]
    assert [r.availability for r in results]==[Availability.UNAVAILABLE]*2+[Availability.AVAILABLE]*3
    assert results[0].price is None and results[2].price.amount==Decimal('12.50')
    assert results[2].price.currency=='SIM' and all(r.simulated for r in results)
    assert all(r.observed_at==now for r in results)


def test_unknown_and_provider_failure_remain_unknown_without_invented_price():
    from backend.app.observations.mock import execute_fixture
    for product,n,code in [('SIM-COMET-BEACON',1,ErrorCode.UNKNOWN_AVAILABILITY),
        ('SIM-NEBULA-KEYBOARD',2,ErrorCode.TEMPORARY_FAILURE)]:
        result=execute_fixture(resolve(ProductIdentity('mock',product),OfferContext()),n)
        assert result.availability==Availability.UNKNOWN and result.error.code==code and result.price is None


def test_raw_provider_exception_is_classified_and_redacted(monkeypatch):
    from backend.app.providers.mock import MockStockProvider
    from backend.app.observations.mock import execute_fixture
    def fail(*a,**kw):raise RuntimeError('FICTIONAL_PROVIDER_SECRET')
    monkeypatch.setattr(MockStockProvider,'check',fail)
    result=execute_fixture(resolve(ProductIdentity('mock','SIM-ORBIT-MOUSE'),OfferContext()),1)
    assert result.error.code==ErrorCode.TEMPORARY_FAILURE and result.observed_at is None
    assert 'FICTIONAL_PROVIDER_SECRET' not in result.error.message and result.price is None


@pytest.mark.parametrize('sequence',[0,-1,True,1.5])
def test_invalid_sequence_is_rejected(sequence):
    from backend.app.observations.mock import execute_fixture
    with pytest.raises(ValueError):execute_fixture(resolve(ProductIdentity('mock','SIM-ORBIT-MOUSE'),OfferContext()),sequence)


def test_cursor_roundtrip_preserves_nullable_sequence_and_utc():
    from backend.app.observations.cursor import Cursor,encode_cursor,decode_cursor
    for sequence in (None,3):
        value=Cursor(product_id=uuid4(),sequence=sequence,started_at=datetime.now(UTC),attempt_id=uuid4())
        assert decode_cursor(encode_cursor(value))==value


@pytest.mark.parametrize('value',['','!invalid','e30','a'*513,'https://example.invalid'])
def test_cursor_rejects_malformed_payloads_without_echo(value):
    from backend.app.observations.cursor import decode_cursor,CursorError
    with pytest.raises(CursorError) as caught:decode_cursor(value)
    assert str(caught.value)=='Invalid history cursor.'


@pytest.mark.parametrize('target,url',[('dev','postgresql+psycopg://postgres:FICTIONAL@127.0.0.1/stocktracker_v2'),
    ('test','postgresql+psycopg://stocktracker_app:FICTIONAL@127.0.0.1/stocktracker_v2'),
    ('dev','postgresql+psycopg://stocktracker_app:FICTIONAL@example.invalid/stocktracker_v2'),
    ('prod','postgresql+psycopg://stocktracker_app:FICTIONAL@127.0.0.1/stocktracker_v2')])
def test_operator_target_rejects_wrong_roles_databases_hosts_or_targets(target,url):
    from backend.app.observations.config import operator_target
    with pytest.raises(ValueError):operator_target(target,environ={'DATABASE_URL':url,'TEST_DATABASE_URL':url})


def test_operator_targets_are_explicit_and_do_not_fall_back():
    from backend.app.observations.config import operator_target
    dev='postgresql+psycopg://stocktracker_app:FICTIONAL@127.0.0.1/stocktracker_v2'
    target=operator_target('dev',environ={'DATABASE_URL':dev})
    assert target.database=='stocktracker_v2' and target.role=='stocktracker_app'
    assert 'FICTIONAL' not in repr(target)
    with pytest.raises(ValueError):operator_target('test',environ={'DATABASE_URL':dev})
