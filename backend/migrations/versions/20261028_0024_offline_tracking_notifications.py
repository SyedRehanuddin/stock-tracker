"""Offline tracking notifications in the existing outbox; no fan-out or recipient authority is provisioned."""
from alembic import op
import sqlalchemy as sa

revision='20261028_0024'
down_revision='20261027_0023'
branch_labels=depends_on=None

OUTBOX_CHECKS = {'ck_notification_outbox_delivery_attempt_limit': "notification_type NOT IN ('RESTOCK','TARGET_PRICE') OR channel "
                                                  "NOT IN ('EMAIL','TELEGRAM') OR (channel = 'EMAIL' AND "
                                                  "attempt_count BETWEEN 0 AND 3) OR (channel = 'TELEGRAM' AND "
                                                  'attempt_count BETWEEN 0 AND 1)',
 'ck_notification_outbox_detached_canceled': "notification_type NOT IN ('RESTOCK','TARGET_PRICE') OR "
                                             "subscription_id IS NOT NULL OR state = 'CANCELED' OR (channel IN "
                                             "('EMAIL','TELEGRAM') AND state IN ('TEST_ACCEPTED','FAILED'))",
 'ck_notification_outbox_lease_shape': '(claim_digest IS NULL AND claimed_at IS NULL AND lease_expires_at IS NULL '
                                       'AND dispatch_started_at IS NULL AND active_attempt_id IS NULL) OR '
                                       '(claim_digest IS NOT NULL AND claimed_at IS NOT NULL AND lease_expires_at '
                                       "IS NOT NULL AND claim_digest ~ '^[0-9a-f]{64}$' AND lease_generation > 0 "
                                       "AND lease_expires_at >= claimed_at + interval '5 seconds' AND "
                                       "lease_expires_at <= claimed_at + interval '300 seconds' AND "
                                       "notification_type IN ('RESTOCK','TARGET_PRICE') AND channel IN "
                                       "('EMAIL','TELEGRAM') AND state IN ('PENDING','RETRY') AND terminal_reason "
                                       'IS NULL AND ((dispatch_started_at IS NULL AND active_attempt_id IS NULL) '
                                       'OR (dispatch_started_at IS NOT NULL AND active_attempt_id IS NOT NULL AND '
                                       'dispatch_started_at >= claimed_at AND dispatch_started_at < '
                                       'lease_expires_at AND last_attempted_at IS NOT NULL AND last_attempted_at '
                                       '= dispatch_started_at AND attempt_count > 0)))',
 'ck_notification_outbox_purpose': '(tracking_decision_id IS NULL AND tracking_origin IS NULL AND '
                                   "delivery_preference_revision IS NULL AND (((channel = 'INTERNAL' AND "
                                   "notification_type = 'RESTOCK' AND event_id IS NOT NULL AND recipient_id IS "
                                   'NOT NULL AND product_id IS NOT NULL AND source_subscription_id IS NOT NULL '
                                   "AND state IN ('PENDING','CANCELED') AND attempt_count = 0 AND "
                                   'last_attempted_at IS NULL AND delivered_at IS NULL AND email_authorization_id '
                                   'IS NULL AND email_identity_digest IS NULL AND email_verified_at IS NULL AND '
                                   "email_consented_at IS NULL) OR (channel = 'EMAIL' AND notification_type = "
                                   "'RESTOCK' AND event_id IS NOT NULL AND recipient_id IS NOT NULL AND "
                                   'product_id IS NOT NULL AND source_subscription_id IS NOT NULL AND '
                                   'email_authorization_id IS NOT NULL AND email_identity_digest IS NOT NULL AND '
                                   "email_identity_digest ~ '^[0-9a-f]{64}$' AND email_verified_at IS NOT NULL "
                                   'AND email_consented_at IS NOT NULL AND email_verified_at <= '
                                   'email_consented_at AND email_consented_at <= created_at AND state IN '
                                   "('PENDING','RETRY','FAILED','CANCELED','TEST_ACCEPTED') AND attempt_count "
                                   "BETWEEN 0 AND 3 AND delivered_at IS NULL AND ((state = 'PENDING' AND "
                                   "(attempt_count = 0 OR dispatch_started_at IS NOT NULL)) OR state = 'CANCELED' "
                                   "OR (state IN ('RETRY','FAILED','TEST_ACCEPTED') AND attempt_count > 0))) OR "
                                   "(channel IN ('EMAIL','TELEGRAM') AND notification_type = "
                                   "'AVAILABILITY_CHANGED' AND event_id IS NULL AND recipient_id IS NULL AND "
                                   'product_id IS NULL AND source_subscription_id IS NULL AND subscription_id IS '
                                   "NOT NULL AND state <> 'TEST_ACCEPTED' AND email_authorization_id IS NULL AND "
                                   'email_identity_digest IS NULL AND email_verified_at IS NULL AND '
                                   'email_consented_at IS NULL)) AND (telegram_binding_id IS NULL AND '
                                   'telegram_authorization_id IS NULL AND telegram_provenance IS NULL) OR '
                                   "(channel = 'TELEGRAM' AND notification_type = 'RESTOCK' AND event_id IS NOT "
                                   'NULL AND recipient_id IS NOT NULL AND product_id IS NOT NULL AND '
                                   'source_subscription_id IS NOT NULL AND telegram_binding_id IS NOT NULL AND '
                                   'telegram_authorization_id IS NOT NULL AND telegram_provenance IS NOT NULL AND '
                                   "telegram_provenance = 'TEST_ONLY' AND email_authorization_id IS NULL AND "
                                   'email_identity_digest IS NULL AND email_verified_at IS NULL AND '
                                   'email_consented_at IS NULL AND state IN '
                                   "('PENDING','CANCELED','TEST_ACCEPTED','FAILED') AND delivered_at IS NULL AND "
                                   "((state = 'PENDING' AND (attempt_count = 0 OR dispatch_started_at IS NOT "
                                   "NULL)) OR (state IN ('TEST_ACCEPTED','FAILED') AND attempt_count = 1) OR "
                                   "(state = 'CANCELED' AND attempt_count BETWEEN 0 AND 1))))) OR "
                                   "(tracking_decision_id IS NOT NULL AND tracking_origin IS NOT NULL AND tracking_origin = 'OFFLINE_FIXTURE'\n"
                                   'AND delivery_preference_revision IS NOT NULL AND event_id IS NULL AND '
                                   'recipient_id IS NOT NULL\n'
                                   'AND product_id IS NOT NULL AND source_subscription_id IS NOT NULL\n'
                                   "AND notification_type IN ('TARGET_PRICE','RESTOCK') AND channel IN "
                                   "('EMAIL','TELEGRAM')\n"
                                   "AND state IN ('PENDING','RETRY','FAILED','CANCELED','TEST_ACCEPTED') AND "
                                   'delivered_at IS NULL\n'
                                   'AND (subscription_id IS NOT NULL OR state IN '
                                   "('CANCELED','FAILED','TEST_ACCEPTED'))\n"
                                   "AND ((channel = 'EMAIL' AND attempt_count BETWEEN 0 AND 3\n"
                                   'AND email_authorization_id IS NOT NULL AND email_identity_digest ~ '
                                   "'^[0-9a-f]{64}$'\n"
                                   'AND email_identity_digest IS NOT NULL AND email_verified_at IS NOT NULL AND '
                                   'email_consented_at IS NOT NULL\n'
                                   'AND email_verified_at <= email_consented_at AND email_consented_at <= '
                                   'created_at\n'
                                   'AND telegram_binding_id IS NULL AND telegram_authorization_id IS NULL AND '
                                   'telegram_provenance IS NULL)\n'
                                   "OR (channel = 'TELEGRAM' AND attempt_count BETWEEN 0 AND 1\n"
                                   'AND telegram_binding_id IS NOT NULL AND telegram_authorization_id IS NOT NULL '
                                   "AND telegram_provenance = 'TEST_ONLY'\n"
                                   'AND telegram_provenance IS NOT NULL AND email_authorization_id IS NULL AND '
                                   'email_identity_digest IS NULL\n'
                                   'AND email_verified_at IS NULL AND email_consented_at IS NULL))\n'
                                   "AND ((state = 'PENDING' AND (attempt_count = 0 OR dispatch_started_at IS NOT "
                                   "NULL)) OR state = 'CANCELED'\n"
                                   "OR (state IN ('RETRY','FAILED','TEST_ACCEPTED') AND attempt_count > 0)))",
 'ck_notification_outbox_terminal_reason': 'terminal_reason IS NULL OR (notification_type IN '
                                           "('RESTOCK','TARGET_PRICE') AND channel IN ('EMAIL','TELEGRAM') AND "
                                           "((state = 'TEST_ACCEPTED' AND terminal_reason = "
                                           "'LOCAL_TEST_ACCEPTED') OR (state = 'CANCELED' AND terminal_reason = "
                                           "'AUTHORIZATION_REVOKED') OR (state = 'FAILED' AND terminal_reason IN "
                                           "('PERMANENT_FAILURE','ATTEMPTS_EXHAUSTED','AMBIGUOUS'))))"}

def upgrade():
    for name,kind in [('tracking_decision_id',sa.Uuid()),('tracking_origin',sa.String(20)),('delivery_preference_revision',sa.Uuid())]:
        op.add_column('notification_outbox',sa.Column(name,kind,nullable=True),schema='stocktracker')
    for name in ('tracking_email_enabled','tracking_telegram_enabled'):
        op.add_column('user_settings',sa.Column(name,sa.Boolean(),nullable=False,server_default=sa.false()),schema='stocktracker')
    op.add_column('user_settings',sa.Column('tracking_delivery_revision',sa.Uuid(),nullable=True),schema='stocktracker')
    for name,expression in OUTBOX_CHECKS.items():
        op.drop_constraint(op.f(name),'notification_outbox',schema='stocktracker',type_='check')
        op.create_check_constraint(op.f(name),'notification_outbox',expression,schema='stocktracker')
    op.drop_constraint(op.f('ck_notification_outbox_notification_type'),'notification_outbox',schema='stocktracker',type_='check')
    op.create_check_constraint(op.f('ck_notification_outbox_notification_type'),'notification_outbox',"notification_type IN ('AVAILABILITY_CHANGED','RESTOCK','TARGET_PRICE')",schema='stocktracker')
    op.drop_constraint(op.f('ck_notification_delivery_attempts_purpose'),'notification_delivery_attempts',schema='stocktracker',type_='check')
    op.create_check_constraint(op.f('ck_notification_delivery_attempts_purpose'),'notification_delivery_attempts',"channel IN ('EMAIL','TELEGRAM') AND notification_type IN ('RESTOCK','TARGET_PRICE')",schema='stocktracker')
    op.create_check_constraint(op.f('ck_user_settings_tracking_delivery_revision'),'user_settings','(NOT tracking_email_enabled AND NOT tracking_telegram_enabled) OR tracking_delivery_revision IS NOT NULL',schema='stocktracker')
    op.create_unique_constraint('uq_tracking_alert_decisions_delivery_reference','tracking_alert_decisions',['id','recipient_id','product_id','origin'],schema='stocktracker')
    op.create_unique_constraint('uq_notification_outbox_tracking_channel','notification_outbox',['tracking_decision_id','recipient_id','channel'],schema='stocktracker')
    op.create_foreign_key('fk_notification_outbox_tracking_decision','notification_outbox','tracking_alert_decisions',
        ['tracking_decision_id','recipient_id','product_id','tracking_origin'],['id','recipient_id','product_id','origin'],
        source_schema='stocktracker',referent_schema='stocktracker',ondelete='RESTRICT')


def downgrade():
    raise RuntimeError('Tracking consent and notification attempt evidence prohibit destructive downgrade')
