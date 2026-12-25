"""Synthetic Free-plan evidence, never actual account funding or credentials."""
from datetime import timedelta
from uuid import uuid4

import pytest

from backend.tests.test_amazon_adapters import NOW
from backend.tests.test_clair_usd_billing import headers


def policy(**changes):
    from backend.app.quotas.usd import ClairFreeSingleRequest
    return ClairFreeSingleRequest(**(dict(verified_at=NOW,
        expires_at=NOW+timedelta(minutes=5), estimated_remaining_usd='0.99',
        request_cost_usd='0.0115', evidence_id=uuid4(), free_plan_verified=True,
        no_card_verified=True, exhaustion_stops_verified=True)|changes))


def test_rounded_balance_is_explicit_estimate_and_expiry_is_local_not_renewal():
    row=policy().window_values()
    assert row['evidence_mode']=='FREE_SINGLE_ESTIMATE'
    assert row['verified_remaining']==990000 and row['cap']==row['unit_cost']==11500
    assert row['starts_at']==row['verified_at']==NOW
    assert row['ends_at']==row['verified_until']==NOW+timedelta(minutes=5)
    assert row['billing_unit']=='USD_MICROS' and row['free_grant']==1000000


@pytest.mark.parametrize('changes', [
    {'estimated_remaining_usd':None}, {'estimated_remaining_usd':'0'},
    {'estimated_remaining_usd':'0.01'}, {'estimated_remaining_usd':'1.000001'},
    {'estimated_remaining_usd':0.99}, {'request_cost_usd':'0.011501'},
    {'request_cost_usd':'0'}, {'expires_at':NOW},
    {'expires_at':NOW+timedelta(minutes=10,microseconds=1)},
    {'free_plan_verified':False}, {'no_card_verified':False},
    {'exhaustion_stops_verified':False}, {'no_card_verified':1},
])
def test_unknown_insufficient_excessive_or_paid_evidence_fails_closed(changes):
    with pytest.raises(ValueError):policy(**changes)


def test_estimate_mode_checks_exact_cost_and_bounded_response_without_inventing_start_balance():
    from backend.app.quotas.usd import USDBilling, validate_usd_headers
    expected=USDBilling(11500,988500,evidence_mode='FREE_SINGLE_ESTIMATE')
    # Both a historical-looking balance and unrelated shared-account consumption
    # are possible; neither funds another request in this single-use mode.
    for balance in ('0.9885','0.9785','0.977','0'):
        validate_usd_headers(headers(**{'X-Balance-Remaining-USD':balance}),expected)


@pytest.mark.parametrize('changes', [
    {'X-Balance-Remaining-USD':'0.99'}, {'X-Balance-Remaining-USD':'1'},
    {'X-Balance-Remaining-USD':'-1'}, {'X-Balance-Remaining-USD':'0.1234567'},
    {'X-Request-Cost-USD':'0.011501'}, {'X-Request-Cost-USD':'0.0114'},
    {'RateLimit-Limit':'100'}, {'RateLimit-Remaining':'11'},
])
def test_estimated_mode_still_rejects_unverifiable_or_conflicting_diagnostics(changes):
    from backend.app.quotas.usd import USDBilling, validate_usd_headers
    from backend.app.providers.amazon.transport import TransportFailure
    with pytest.raises(TransportFailure):
        validate_usd_headers(headers(**changes),USDBilling(11500,988500,evidence_mode='FREE_SINGLE_ESTIMATE'))


@pytest.mark.parametrize('name', ['X-Balance-Remaining-USD','X-Request-Cost-USD',
    'RateLimit-Limit','RateLimit-Remaining'])
def test_estimated_mode_never_accepts_missing_or_duplicate_headers(name):
    import httpx2
    from backend.app.quotas.usd import USDBilling, validate_usd_headers
    from backend.app.providers.amazon.transport import TransportFailure
    missing=headers();del missing[name]
    duplicate=httpx2.Headers(list(headers().multi_items())+[(name,headers()[name])])
    for value in (missing,duplicate):
        with pytest.raises(TransportFailure):
            validate_usd_headers(value,USDBilling(11500,988500,evidence_mode='FREE_SINGLE_ESTIMATE'))


def test_prior_nineteen_revisions_keep_exact_evidence_shape():
    from backend.app.database import migrations as m
    from alembic.script import ScriptDirectory
    from io import StringIO
    from alembic import command
    for revision in m.REVISION_TABLES:
        window=m.metadata_for_revision(revision).tables.get('stocktracker.provider_quota_windows')
        if window is not None:
            assert ('evidence_mode' in window.c)==(revision in {'20261025_0020','20261025_0021','20261027_0022','20261028_0024','20261029_0025','20261027_0023','20261101_0026', '20261223_0027','20261224_0028','20261224_0029','20261224_0030','20261224_0031','20261224_0032','20261224_0033','20261224_0034','20261225_0035',m.REVISION})
    assert ScriptDirectory.from_config(m.alembic_config()).get_revision('20261025_0020').down_revision=='20261025_0019'
    output=StringIO()
    command.upgrade(m.alembic_config(output_buffer=output),'20261025_0019:20261025_0020',sql=True)
    sql=output.getvalue()
    assert 'ADD COLUMN evidence_mode' in sql and "DEFAULT 'EXACT_ACCOUNT'" in sql
    assert 'CREATE TABLE' not in sql and 'DROP ' not in sql and 'INSERT INTO' not in sql
    assert 'GRANT' not in sql and 'UPDATE stocktracker.user_subscriptions' not in sql
