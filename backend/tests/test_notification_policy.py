"""Internal restock policy, independent of clocks, due times or contact delivery."""
from itertools import product
import pytest


@pytest.mark.parametrize('active,subscribed,enabled,paused',list(product([False,True],repeat=4)))
def test_recipient_policy_matrix(active,subscribed,enabled,paused):
    from backend.app.notifications.eligibility import eligible
    assert eligible('ACTIVE' if active else 'DISABLED','ACTIVE' if subscribed else 'PAUSED',
        notifications_enabled=enabled,paused=paused) is (active and subscribed and enabled and not paused)


def test_missing_settings_use_existing_defaults_and_unknown_status_is_denied():
    from backend.app.notifications.eligibility import eligible
    assert eligible('ACTIVE','ACTIVE') is True
    assert eligible('ADMIN','ACTIVE') is False
    assert eligible('ACTIVE','invalid') is False
    assert eligible('ACTIVE','ACTIVE',notifications_enabled=None) is False
    assert eligible('ACTIVE','ACTIVE',paused=None) is False


def test_revision_seven_and_outbox_shape_preserve_prior_schema():
    from io import StringIO
    from alembic import command
    from backend.app.database import migrations as m
    from backend.app.database.models import NotificationOutbox
    from sqlalchemy import UniqueConstraint
    assert m.REVISION=='20261224_0033'
    for suffix in range(1,7):
        table=m.metadata_for_revision(f'20261017_{suffix:04}').tables['stocktracker.notification_outbox']
        assert 'event_id' not in table.c and table.c.subscription_id.nullable is False
        assert table.c.channel.type.enums==['EMAIL','TELEGRAM']
    table=NotificationOutbox.__table__
    assert {'event_id','recipient_id','product_id','source_subscription_id'}<=set(table.c.keys())
    assert table.c.subscription_id.nullable
    assert any(isinstance(c,UniqueConstraint) and list(c.columns.keys())==['event_id','recipient_id','channel'] for c in table.constraints)
    buffer=StringIO();command.upgrade(m.alembic_config(output_buffer=buffer),'20261017_0006:20261017_0007',sql=True)
    sql=buffer.getvalue()
    assert 'ADD COLUMN event_id UUID' in sql and 'CREATE TABLE' not in sql
    assert 'INTERNAL' in sql and 'CANCELED' in sql
    assert 'POSTCOMPILE' not in sql
