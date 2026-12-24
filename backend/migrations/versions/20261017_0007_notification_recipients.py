"""Event-time recipient snapshots and internal work in the existing outbox.
Revision ID: 20261017_0007
Revises: 20261017_0006
"""
from alembic import op
import sqlalchemy as sa
revision='20261017_0007'
down_revision='20261017_0006'
branch_labels=None
depends_on=None


def upgrade():
    op.create_unique_constraint('uq_user_subscriptions_recipient_reference','user_subscriptions',['id','user_id','product_id'],schema='stocktracker')
    op.create_unique_constraint('uq_stock_events_product_reference','stock_events',['id','product_id'],schema='stocktracker')
    for name in ('event_id','recipient_id','product_id','source_subscription_id'):
        op.add_column('notification_outbox',sa.Column(name,sa.Uuid(),nullable=True),schema='stocktracker')
    op.alter_column('notification_outbox','subscription_id',nullable=True,existing_type=sa.Uuid(),schema='stocktracker')
    op.create_foreign_key('fk_notification_outbox_recipient_id_users','notification_outbox','users',['recipient_id'],['id'],source_schema='stocktracker',referent_schema='stocktracker',ondelete='RESTRICT')
    op.create_foreign_key('fk_notification_outbox_event_product','notification_outbox','stock_events',['event_id','product_id'],['id','product_id'],source_schema='stocktracker',referent_schema='stocktracker',ondelete='RESTRICT')
    op.create_foreign_key('fk_notification_outbox_recipient_subscription','notification_outbox','user_subscriptions',['subscription_id','recipient_id','product_id'],['id','user_id','product_id'],source_schema='stocktracker',referent_schema='stocktracker',ondelete='RESTRICT')
    op.create_unique_constraint('uq_notification_outbox_event_recipient_channel','notification_outbox',['event_id','recipient_id','channel'],schema='stocktracker')
    op.drop_constraint(op.f('ck_notification_outbox_notification_type'),'notification_outbox',type_='check',schema='stocktracker')
    op.create_check_constraint(op.f('ck_notification_outbox_notification_type'),'notification_outbox',"notification_type IN ('AVAILABILITY_CHANGED','RESTOCK')",schema='stocktracker')
    op.drop_constraint(op.f('ck_notification_outbox_delivery_channel'),'notification_outbox',type_='check',schema='stocktracker')
    op.create_check_constraint(op.f('ck_notification_outbox_delivery_channel'),'notification_outbox',"channel IN ('EMAIL','TELEGRAM','INTERNAL')",schema='stocktracker')
    op.drop_constraint(op.f('ck_notification_outbox_delivery_state'),'notification_outbox',type_='check',schema='stocktracker')
    op.create_check_constraint(op.f('ck_notification_outbox_delivery_state'),'notification_outbox',"state IN ('PENDING','RETRY','DELIVERED','FAILED','CANCELED')",schema='stocktracker')
    op.create_check_constraint(op.f('ck_notification_outbox_purpose'),'notification_outbox',"(channel = 'INTERNAL' AND notification_type = 'RESTOCK' AND event_id IS NOT NULL AND recipient_id IS NOT NULL AND product_id IS NOT NULL AND source_subscription_id IS NOT NULL AND state IN ('PENDING','CANCELED') AND attempt_count = 0 AND last_attempted_at IS NULL AND delivered_at IS NULL) OR (channel IN ('EMAIL','TELEGRAM') AND notification_type = 'AVAILABILITY_CHANGED' AND event_id IS NULL AND recipient_id IS NULL AND product_id IS NULL AND source_subscription_id IS NULL AND subscription_id IS NOT NULL)",schema='stocktracker')
    op.create_check_constraint(op.f('ck_notification_outbox_source_subscription'),'notification_outbox','subscription_id IS NULL OR source_subscription_id IS NULL OR subscription_id = source_subscription_id',schema='stocktracker')
    op.create_check_constraint(op.f('ck_notification_outbox_detached_canceled'),'notification_outbox',"channel <> 'INTERNAL' OR subscription_id IS NOT NULL OR state = 'CANCELED'",schema='stocktracker')
    op.create_index('ix_notification_outbox_recipient','notification_outbox',['recipient_id','created_at','id'],schema='stocktracker')


def downgrade():
    raise RuntimeError('Recipient history downgrade requires explicit retention review; no automatic destructive downgrade.')
