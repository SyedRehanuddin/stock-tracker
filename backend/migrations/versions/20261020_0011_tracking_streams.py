"""Offline tracking scopes, immutable streams and optional observation metadata.

Revision ID: 20261020_0011
Revises: 20261017_0010
No legacy data rewrite, provider execution or real event support.
"""
from alembic import op
import sqlalchemy as sa

revision = '20261020_0011'
down_revision = '20261017_0010'
branch_labels = None
depends_on = None

# Frozen SQL; never import evolving application declarations from migrations.
STREAM_CHECKS = {'identity': "namespace = 'amazon-in' AND NOT simulated AND external_id ~ '^[A-Z0-9]{10}$'", 'scope': "tracking_context = 'GENERAL' OR tracking_context ~ '^PIN:[1-9][0-9]{5}$'", 'provider': "provider_id <> 'mock-stock' AND provider_id ~ '^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$'", 'offer': "offer_key ~ '^[0-9a-f]{64}$'", 'baseline': "baseline_version ~ '^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$'"}

ATTEMPT_CHECKS = {'tracking_shape': '(stream_id IS NULL AND stream_sequence IS NULL AND tracking_context IS NULL AND verified_pin IS NULL AND source_product_name IS NULL AND image_url IS NULL AND reference_price_amount IS NULL AND reference_price_currency IS NULL AND reference_price_kind IS NULL AND customer_rating IS NULL AND ratings_count IS NULL) OR (stream_id IS NOT NULL AND stream_sequence IS NOT NULL AND stream_sequence > 0 AND tracking_context IS NOT NULL AND NOT simulated AND mock_sequence IS NULL)', 'pin_evidence': "stream_id IS NULL OR ((tracking_context = 'GENERAL' AND verified_pin IS NULL) OR (tracking_context ~ '^PIN:[1-9][0-9]{5}$' AND (verified_pin IS NULL OR verified_pin = substring(tracking_context FROM 5)) AND (availability = 'UNKNOWN' OR verified_pin IS NOT NULL)))", 'tracking_name': "(source_product_name IS NULL OR (length(btrim(source_product_name)) > 0 AND source_product_name = btrim(source_product_name))) AND (stream_id IS NULL OR availability = 'UNKNOWN' OR source_product_name IS NOT NULL)", 'tracking_currency': "stream_id IS NULL OR price_currency IS NULL OR price_currency = 'INR'", 'reference_price': "(reference_price_amount IS NULL AND reference_price_currency IS NULL AND reference_price_kind IS NULL) OR (stream_id IS NOT NULL AND reference_price_amount IS NOT NULL AND reference_price_currency IS NOT NULL AND reference_price_kind IS NOT NULL AND reference_price_amount >= 0 AND reference_price_amount::text NOT IN ('NaN','Infinity','-Infinity') AND reference_price_currency = 'INR' AND reference_price_kind IN ('MRP','LIST_PRICE') AND availability IN ('AVAILABLE','UNAVAILABLE'))", 'tracking_image': "image_url IS NULL OR (length(image_url) <= 2048 AND image_url ~ '^https://m[.]media-amazon[.]com/images/[A-Za-z0-9/_.!~()*,-]+$' AND lower(image_url) ~ '[.](jpg|jpeg|png|webp|gif|avif)$' AND image_url !~ '/[.][.]?(/|$)')", 'rating': "customer_rating IS NULL OR (customer_rating >= 0 AND customer_rating <= 5 AND customer_rating::text NOT IN ('NaN','Infinity','-Infinity'))", 'ratings_count': '(ratings_count IS NULL OR ratings_count >= 0) AND (ratings_count IS NULL OR ratings_count <> 0 OR customer_rating IS NULL)', 'tracking_metadata': "error_code IS NULL OR error_code NOT IN ('IDENTITY_MISMATCH','INVALID_DATA','PRODUCT_NOT_FOUND') OR (image_url IS NULL AND reference_price_amount IS NULL AND customer_rating IS NULL AND ratings_count IS NULL)"}


STREAM_CHECKS.update({
    'offer_seller_id': 'offer_seller_id IS NULL OR (offer_seller_id = btrim(offer_seller_id) AND length(offer_seller_id) > 0)',
    'offer_condition': 'offer_condition IS NULL OR (offer_condition = btrim(offer_condition) AND length(offer_condition) > 0)',
})


def upgrade():
    op.create_unique_constraint('uq_products_tracking_reference', 'products',
        ['id','namespace','external_id','delivery_region','simulated'], schema='stocktracker')
    op.create_table('observation_streams',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('product_id', sa.Uuid(), nullable=False),
        sa.Column('namespace', sa.String(64), nullable=False),
        sa.Column('external_id', sa.String(10), nullable=False),
        sa.Column('tracking_context', sa.String(10), nullable=False),
        sa.Column('simulated', sa.Boolean(), nullable=False),
        sa.Column('provider_id', sa.String(64), nullable=False),
        sa.Column('offer_key', sa.String(64), nullable=False),
        sa.Column('offer_seller_id', sa.String(256), nullable=True),
        sa.Column('offer_condition', sa.String(64), nullable=True),
        sa.Column('baseline_version', sa.String(64), nullable=False),
        sa.PrimaryKeyConstraint('id', name='pk_observation_streams'),
        sa.UniqueConstraint('product_id','provider_id','tracking_context','offer_key','baseline_version', name='uq_observation_streams_context'),
        sa.UniqueConstraint('id','product_id','provider_id','tracking_context', name='uq_observation_streams_attempt_reference'),
        sa.ForeignKeyConstraint(['product_id','namespace','external_id','tracking_context','simulated'],
            ['stocktracker.products.id','stocktracker.products.namespace','stocktracker.products.external_id',
             'stocktracker.products.delivery_region','stocktracker.products.simulated'],
            ondelete='RESTRICT', name='fk_observation_streams_product_scope'),
        *(sa.CheckConstraint(expression, name=op.f('ck_observation_streams_' + name)) for name, expression in STREAM_CHECKS.items()),
        schema='stocktracker')
    op.execute('REVOKE UPDATE ON stocktracker.observation_streams FROM stocktracker_app')
    columns = (
        ('stream_id', sa.Uuid()), ('stream_sequence', sa.BigInteger()),
        ('tracking_context', sa.String(10)), ('verified_pin', sa.String(6)),
        ('source_product_name', sa.String(512)), ('image_url', sa.String(2048)),
        ('reference_price_amount', sa.Numeric()), ('reference_price_currency', sa.String(3)),
        ('reference_price_kind', sa.String(16)), ('customer_rating', sa.Numeric()),
        ('ratings_count', sa.BigInteger()),
    )
    for name, datatype in columns:
        op.add_column('stock_check_attempts', sa.Column(name, datatype, nullable=True), schema='stocktracker')
    op.create_foreign_key('fk_stock_check_attempts_stream_context', 'stock_check_attempts', 'observation_streams',
        ['stream_id','product_id','provider_id','tracking_context'],
        ['id','product_id','provider_id','tracking_context'], source_schema='stocktracker', referent_schema='stocktracker', ondelete='RESTRICT')
    for name, expression in ATTEMPT_CHECKS.items():
        op.create_check_constraint(op.f('ck_stock_check_attempts_' + name), 'stock_check_attempts', expression, schema='stocktracker')
    op.create_index('uq_stock_check_attempts_stream_sequence', 'stock_check_attempts', ['stream_id','stream_sequence'], unique=True, schema='stocktracker')


def downgrade():
    raise RuntimeError('Tracking evidence requires retention review; no automatic destructive downgrade.')
