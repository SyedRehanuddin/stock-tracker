"""One-shot contracts are offline; no provider configuration or network."""
from datetime import datetime, timedelta, timezone
from dataclasses import replace
from uuid import uuid4

import pytest


def approval():
    from backend.app.real_checks.one_shot import OneShotApproval
    return OneShotApproval(owner_id=uuid4(), subscription_id=uuid4(), stream_id=uuid4(),
        request_id=uuid4(), window_id=uuid4(), approval_revision=uuid4(), evidence_id=uuid4(),
        expires_at=datetime.now(timezone.utc)+timedelta(minutes=2))


def test_exact_finite_operator_authorization_is_required():
    value=approval()
    for key in ('owner_id','subscription_id','stream_id','request_id','window_id','approval_revision','evidence_id'):
        with pytest.raises(ValueError): replace(value,**{key:str(uuid4())})
    with pytest.raises(ValueError): replace(value,expires_at=datetime.now())


def test_new_private_routes_are_absent_from_default_app():
    from backend.app.main import create_app
    assert not any('clair-private' in p for p in create_app().openapi()['paths'])
    assert not any('clair-private' in p for p in create_app(clair_private=True).openapi()['paths'])
    paths=create_app(tracking_preview=True,clair_private=True).openapi()['paths']
    assert set(paths['/api/watchlist/{subscription_id}/clair-private/consent'])=={'post','delete'}
    assert set(paths['/api/watchlist/{subscription_id}/clair-private/history'])=={'get'}


def test_private_origin_does_not_relabel_existing_offline_history():
    from backend.app.observations.price_history import EvidenceOrigin
    assert {o.value for o in EvidenceOrigin}=={'OFFLINE_FIXTURE','UNVERIFIED'}


def test_additive_one_shot_schema_keeps_the_previous_seventeen_revisions():
    from io import StringIO
    from alembic import command
    from backend.app.database import migrations as m
    old=m.metadata_for_revision('20261023_0017')
    latest=m.metadata_for_revision('20261027_0022')
    assert len(old.tables)==22 and sum(len(t.constraints) for t in old.tables.values())==214
    assert len(latest.tables)==23 and sum(len(t.constraints) for t in latest.tables.values())==228
    assert 'stocktracker.clair_one_shot_authorizations' not in old.tables
    output=StringIO()
    command.upgrade(m.alembic_config(output_buffer=output),'20261023_0017:20261024_0018',sql=True)
    sql=output.getvalue()
    assert sql.count('CREATE TABLE ')==1 and 'DROP ' not in sql
    assert 'INSERT INTO ' not in sql
    assert 'REVOKE INSERT,UPDATE,DELETE ON stocktracker.clair_one_shot_authorizations' in sql
    assert 'GRANT UPDATE(consented_at)' in sql
    assert 'UPDATE stocktracker.user_subscriptions' not in sql
