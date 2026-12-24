"""Narrow offline-only outbox extension and exact pre-extension schema projections."""
from sqlalchemy import CheckConstraint,ForeignKeyConstraint,UniqueConstraint,String
from sqlalchemy.schema import conv

LEGACY={}
NEW_PURPOSE="""tracking_decision_id IS NOT NULL AND tracking_origin IS NOT NULL AND tracking_origin = 'OFFLINE_FIXTURE'
AND delivery_preference_revision IS NOT NULL AND event_id IS NULL AND recipient_id IS NOT NULL
AND product_id IS NOT NULL AND source_subscription_id IS NOT NULL
AND notification_type IN ('TARGET_PRICE','RESTOCK') AND channel IN ('EMAIL','TELEGRAM')
AND state IN ('PENDING','RETRY','FAILED','CANCELED','TEST_ACCEPTED') AND delivered_at IS NULL
AND (subscription_id IS NOT NULL OR state IN ('CANCELED','FAILED','TEST_ACCEPTED'))
AND ((channel = 'EMAIL' AND attempt_count BETWEEN 0 AND 3
AND email_authorization_id IS NOT NULL AND email_identity_digest ~ '^[0-9a-f]{64}$'
AND email_identity_digest IS NOT NULL AND email_verified_at IS NOT NULL AND email_consented_at IS NOT NULL
AND email_verified_at <= email_consented_at AND email_consented_at <= created_at
AND telegram_binding_id IS NULL AND telegram_authorization_id IS NULL AND telegram_provenance IS NULL)
OR (channel = 'TELEGRAM' AND attempt_count BETWEEN 0 AND 1
AND telegram_binding_id IS NOT NULL AND telegram_authorization_id IS NOT NULL AND telegram_provenance = 'TEST_ONLY'
AND telegram_provenance IS NOT NULL AND email_authorization_id IS NULL AND email_identity_digest IS NULL
AND email_verified_at IS NULL AND email_consented_at IS NULL))
AND ((state = 'PENDING' AND (attempt_count = 0 OR dispatch_started_at IS NOT NULL)) OR state = 'CANCELED'
OR (state IN ('RETRY','FAILED','TEST_ACCEPTED') AND attempt_count > 0))"""


def replace(table,name,expression):
    for check in list(table.constraints):
        if str(check.name)==name:table.constraints.remove(check)
    table.append_constraint(CheckConstraint(expression,name=conv(name)))


def extend(outbox,attempt,settings,decision):
    for model in (outbox,attempt):
        LEGACY[model.__tablename__]={str(c.name):str(c.sqltext) for c in model.__table__.constraints if isinstance(c,CheckConstraint) and not c._type_bound}
    t=outbox.__table__;old=LEGACY['notification_outbox']
    purpose="(tracking_decision_id IS NULL AND tracking_origin IS NULL AND delivery_preference_revision IS NULL AND ("+old['ck_notification_outbox_purpose']+")) OR ("+NEW_PURPOSE+')'
    replace(t,'ck_notification_outbox_purpose',purpose)
    for name in ('lease_shape','terminal_reason'):
        replace(t,'ck_notification_outbox_'+name,old['ck_notification_outbox_'+name].replace("notification_type = 'RESTOCK'","notification_type IN ('RESTOCK','TARGET_PRICE')"))
    for name in ('detached_canceled','delivery_attempt_limit'):
        replace(t,'ck_notification_outbox_'+name,old['ck_notification_outbox_'+name].replace("notification_type <> 'RESTOCK'","notification_type NOT IN ('RESTOCK','TARGET_PRICE')"))
    t.append_constraint(UniqueConstraint('tracking_decision_id','recipient_id','channel',name='uq_notification_outbox_tracking_channel'))
    decision.__table__.append_constraint(UniqueConstraint('id','recipient_id','product_id','origin',name='uq_tracking_alert_decisions_delivery_reference'))
    t.append_constraint(ForeignKeyConstraint(['tracking_decision_id','recipient_id','product_id','tracking_origin'],
        ['stocktracker.tracking_alert_decisions.'+c for c in ('id','recipient_id','product_id','origin')],
        name='fk_notification_outbox_tracking_decision',ondelete='RESTRICT'))
    replace(attempt.__table__,'ck_notification_delivery_attempts_purpose',LEGACY['notification_delivery_attempts']['ck_notification_delivery_attempts_purpose'].replace("notification_type = 'RESTOCK'","notification_type IN ('RESTOCK','TARGET_PRICE')"))
    settings.__table__.append_constraint(CheckConstraint('(NOT tracking_email_enabled AND NOT tracking_telegram_enabled) OR tracking_delivery_revision IS NOT NULL',name='tracking_delivery_revision'))


def before_tracking_delivery(metadata):
    for table in list(metadata.tables.values()):
        if table.name=='notification_outbox' and 'tracking_decision_id' in table.c:
            for constraint in list(table.constraints):
                if str(constraint.name) in {'uq_notification_outbox_tracking_channel','fk_notification_outbox_tracking_decision'}:
                    for fk in getattr(constraint,'elements',[]):table.foreign_keys.discard(fk);fk.parent.foreign_keys.discard(fk)
                    table.constraints.remove(constraint)
            for name,expression in LEGACY['notification_outbox'].items():replace(table,name,expression)
            replace(table,'ck_notification_outbox_notification_type',"notification_type IN ('AVAILABILITY_CHANGED','RESTOCK')")
            table.c.notification_type.type=String(20)
            for name in ('tracking_decision_id','tracking_origin','delivery_preference_revision'):table._columns.remove(table.c[name])
        elif table.name=='notification_delivery_attempts':
            for name,expression in LEGACY['notification_delivery_attempts'].items():replace(table,name,expression)
        elif table.name=='tracking_alert_decisions':
            for constraint in list(table.constraints):
                if str(constraint.name)=='uq_tracking_alert_decisions_delivery_reference':table.constraints.remove(constraint)
        elif table.name=='user_settings' and 'tracking_email_enabled' in table.c:
            for constraint in list(table.constraints):
                if str(constraint.name)=='ck_user_settings_tracking_delivery_revision':table.constraints.remove(constraint)
            for name in ('tracking_email_enabled','tracking_telegram_enabled','tracking_delivery_revision'):table._columns.remove(table.c[name])
