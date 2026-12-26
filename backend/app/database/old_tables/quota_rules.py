"""Current SQL rules; migrations keep independent frozen copies."""
LEGACY_WINDOW_CHECKS={
    'provider_cost': "(provider_id = 'amazon-scraper-api' AND unit_cost = 5 AND free_grant <= 5000) OR (provider_id = 'clair' AND unit_cost = 1 AND free_grant <= 200)",
    'verification': 'entitlement_verified AND boundary_verified AND paid_spend_blocked',
    'limits': 'unit_cost <= cap AND cap < free_grant AND cap <= verified_remaining AND verified_remaining > 0 AND verified_remaining <= free_grant',
    'window': 'isfinite(starts_at) AND isfinite(ends_at) AND starts_at < ends_at',
    'evidence_time': 'isfinite(verified_at) AND isfinite(verified_until) AND starts_at <= verified_at AND verified_at < verified_until AND verified_until <= ends_at',
}
EVIDENCE_MODE_0020 = "evidence_mode = 'EXACT_ACCOUNT' OR (evidence_mode = 'FREE_SINGLE_ESTIMATE' AND provider_id = 'clair' AND billing_unit = 'USD_MICROS' AND unit_cost <= 11500 AND cap = unit_cost AND free_grant = 1000000 AND starts_at = verified_at AND ends_at = verified_until AND ends_at <= starts_at + interval '10 minutes')"
WINDOW_CHECKS={**LEGACY_WINDOW_CHECKS,
    'asa_successor': "(asa_retained_job_id IS NULL AND asa_retained_debit_id IS NULL AND asa_stopped_revision IS NULL) OR (asa_retained_job_id IS NOT NULL AND asa_retained_debit_id IS NOT NULL AND asa_stopped_revision IS NOT NULL AND provider_id = 'amazon-scraper-api' AND evidence_mode = 'ASA_FREE_SNAPSHOT' AND billing_unit = 'LEGACY_UNITS' AND cap = 5 AND unit_cost = 5 AND verified_remaining >= 10)",
    'evidence_mode': EVIDENCE_MODE_0020 + " OR (evidence_mode = 'ASA_FREE_SNAPSHOT' AND provider_id = 'amazon-scraper-api' AND billing_unit = 'LEGACY_UNITS' AND cap = 5 AND unit_cost = 5 AND starts_at = verified_at AND ends_at = verified_until AND ends_at <= starts_at + interval '5 minutes')",
    'provider_cost': "(billing_unit = 'LEGACY_UNITS' AND ("+LEGACY_WINDOW_CHECKS['provider_cost']+")) OR (billing_unit = 'USD_MICROS' AND provider_id = 'clair' AND unit_cost > 0 AND free_grant <= 1000000)",
}
RESERVATION_CHECKS={
    'state': "state IN ('RESERVED','UNCERTAIN','CHARGED','RELEASED')",
    'units': 'units > 0',
    'timestamps': 'isfinite(created_at) AND (dispatched_at IS NULL OR (isfinite(dispatched_at) AND dispatched_at >= created_at)) AND (settled_at IS NULL OR (isfinite(settled_at) AND settled_at >= created_at)) AND (dispatched_at IS NULL OR (settled_at IS NOT NULL AND settled_at >= dispatched_at))',
    'lifecycle': "(state = 'RESERVED' AND dispatched_at IS NULL AND settled_at IS NULL) OR (state = 'UNCERTAIN' AND settled_at IS NOT NULL) OR (state = 'CHARGED' AND dispatched_at IS NOT NULL AND settled_at IS NOT NULL) OR (state = 'RELEASED' AND dispatched_at IS NULL AND settled_at IS NOT NULL)",
}
