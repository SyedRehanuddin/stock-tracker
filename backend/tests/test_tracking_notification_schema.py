"""New offline tracking work shares the old outbox but cannot become live delivery."""
from backend.app.database import models as db,migrations as m


def test_tracking_work_requires_owner_decision_origin_and_separate_consent_revision():
    assert {'tracking_decision_id','tracking_origin','delivery_preference_revision'}<=set(db.NotificationOutbox.__table__.c.keys())
    assert {'tracking_email_enabled','tracking_telegram_enabled','tracking_delivery_revision'}<=set(db.UserSettings.__table__.c.keys())
    assert 'TARGET_PRICE' in db.NotificationType.__members__
    assert any(c.name=='uq_notification_outbox_tracking_channel' for c in db.NotificationOutbox.__table__.constraints)


def test_previous_twenty_three_revisions_keep_exact_outbox_and_decision_shapes():
    old=m.metadata_for_revision('20261027_0023')
    assert len(old.tables)==25 and sum(len(t.constraints) for t in old.tables.values())==243
    assert 'tracking_decision_id' not in old.tables['stocktracker.notification_outbox'].c
    assert 'tracking_email_enabled' not in old.tables['stocktracker.user_settings'].c
    assert not any(c.name=='uq_tracking_alert_decisions_delivery_reference' for c in old.tables['stocktracker.tracking_alert_decisions'].constraints)


def test_tracking_notification_revision_is_additive_and_has_no_business_updates():
    from io import StringIO
    from alembic.script import ScriptDirectory
    from alembic import command
    revision=ScriptDirectory.from_config(m.alembic_config()).get_revision('20261028_0024')
    assert revision.down_revision=='20261027_0023'
    output=StringIO();command.upgrade(m.alembic_config(output_buffer=output),'20261027_0023:20261028_0024',sql=True)
    ddl=output.getvalue()
    assert 'DROP TABLE' not in ddl and 'TRUNCATE' not in ddl and 'UPDATE stocktracker.user_' not in ddl
    assert 'ADD COLUMN tracking_decision_id' in ddl and 'ADD COLUMN tracking_delivery_revision' in ddl
    assert 'ck_notification_outbox_ck_notification_outbox' not in ddl
