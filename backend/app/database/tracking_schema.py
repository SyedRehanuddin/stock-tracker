"""Current R2 SQL integrity rules; revision 0011 carries its own frozen copies."""

STREAM_CHECKS = {
    'identity': "namespace = 'amazon-in' AND NOT simulated AND external_id ~ '^[A-Z0-9]{10}$'",
    'scope': "tracking_context = 'GENERAL' OR tracking_context ~ '^PIN:[1-9][0-9]{5}$'",
    'provider': "provider_id <> 'mock-stock' AND provider_id ~ '^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$'",
    'offer': "offer_key ~ '^[0-9a-f]{64}$'",
    'baseline': "baseline_version ~ '^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$'",
    'offer_seller_id': "offer_seller_id IS NULL OR (offer_seller_id = btrim(offer_seller_id) AND length(offer_seller_id) > 0)",
    'offer_condition': "offer_condition IS NULL OR (offer_condition = btrim(offer_condition) AND length(offer_condition) > 0)",
}

ATTEMPT_CHECKS = {
    'tracking_shape': "(stream_id IS NULL AND stream_sequence IS NULL AND tracking_context IS NULL AND verified_pin IS NULL AND source_product_name IS NULL AND image_url IS NULL AND reference_price_amount IS NULL AND reference_price_currency IS NULL AND reference_price_kind IS NULL AND customer_rating IS NULL AND ratings_count IS NULL) OR (stream_id IS NOT NULL AND stream_sequence IS NOT NULL AND stream_sequence > 0 AND tracking_context IS NOT NULL AND NOT simulated AND mock_sequence IS NULL)",
    'pin_evidence': "stream_id IS NULL OR ((tracking_context = 'GENERAL' AND verified_pin IS NULL) OR (tracking_context ~ '^PIN:[1-9][0-9]{5}$' AND (verified_pin IS NULL OR verified_pin = substring(tracking_context FROM 5)) AND (availability = 'UNKNOWN' OR verified_pin IS NOT NULL)))",
    'tracking_name': "(source_product_name IS NULL OR (length(btrim(source_product_name)) > 0 AND source_product_name = btrim(source_product_name))) AND (stream_id IS NULL OR availability = 'UNKNOWN' OR source_product_name IS NOT NULL)",
    'tracking_currency': "stream_id IS NULL OR price_currency IS NULL OR price_currency = 'INR'",
    'reference_price': "(reference_price_amount IS NULL AND reference_price_currency IS NULL AND reference_price_kind IS NULL) OR (stream_id IS NOT NULL AND reference_price_amount IS NOT NULL AND reference_price_currency IS NOT NULL AND reference_price_kind IS NOT NULL AND reference_price_amount >= 0 AND reference_price_amount::text NOT IN ('NaN','Infinity','-Infinity') AND reference_price_currency = 'INR' AND reference_price_kind IN ('MRP','LIST_PRICE') AND availability IN ('AVAILABLE','UNAVAILABLE'))",
    'tracking_image': "image_url IS NULL OR (length(image_url) <= 2048 AND image_url ~ '^https://m[.]media-amazon[.]com/images/[A-Za-z0-9/_.!~()*,-]+$' AND lower(image_url) ~ '[.](jpg|jpeg|png|webp|gif|avif)$' AND image_url !~ '/[.][.]?(/|$)')",
    'rating': "customer_rating IS NULL OR (customer_rating >= 0 AND customer_rating <= 5 AND customer_rating::text NOT IN ('NaN','Infinity','-Infinity'))",
    'ratings_count': "(ratings_count IS NULL OR ratings_count >= 0) AND (ratings_count IS NULL OR ratings_count <> 0 OR customer_rating IS NULL)",
    'tracking_metadata': "error_code IS NULL OR error_code NOT IN ('IDENTITY_MISMATCH','INVALID_DATA','PRODUCT_NOT_FOUND') OR (image_url IS NULL AND reference_price_amount IS NULL AND customer_rating IS NULL AND ratings_count IS NULL)",
}
