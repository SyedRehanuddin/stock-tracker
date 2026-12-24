"""Exact offline job row invariants, mirrored in the frozen migration."""
JOB_CHECKS = {
    'asa_successor': "asa_successor_of IS NULL OR (kind = 'PROVIDER_EXECUTION' AND cycle_number = 3 AND asa_successor_of <> id)",
    'state': "state IN ('READY','LEASED','INTENT','VALIDATED_OFFLINE','CANCELED','RECONCILE','COMPLETED')",
    'cycle': 'cycle_number > 0',
    'kind': "(kind = 'LIFECYCLE' AND cycle_number = 1 AND state <> 'COMPLETED') OR (kind IN ('OFFLINE_EXECUTION','PROVIDER_EXECUTION') AND state <> 'VALIDATED_OFFLINE')",
    'origin': "source_origin = 'OFFLINE_FIXTURE' OR (kind = 'PROVIDER_EXECUTION' AND source_origin = 'NATIVE_HTTPS')",
    'generation': 'generation >= 0',
    'finite': 'isfinite(created_at) AND (claimed_at IS NULL OR isfinite(claimed_at)) AND (lease_expires_at IS NULL OR isfinite(lease_expires_at)) AND (dispatch_intent_at IS NULL OR isfinite(dispatch_intent_at)) AND (finished_at IS NULL OR (isfinite(finished_at) AND finished_at >= created_at))',
    'lease': "(claim_digest IS NULL AND claimed_at IS NULL AND lease_expires_at IS NULL) OR (claim_digest IS NOT NULL AND claim_digest ~ '^[0-9a-f]{64}$' AND claimed_at IS NOT NULL AND lease_expires_at IS NOT NULL AND generation > 0 AND lease_expires_at >= claimed_at + interval '5 seconds' AND lease_expires_at <= claimed_at + interval '300 seconds')",
    'sponsor': '(sponsor_id IS NULL AND subscription_id IS NULL AND subscription_updated_at IS NULL AND settings_updated_at IS NULL) OR (sponsor_id IS NOT NULL AND subscription_id IS NOT NULL AND subscription_updated_at IS NOT NULL AND isfinite(subscription_updated_at) AND (settings_updated_at IS NULL OR isfinite(settings_updated_at)))',
    'lifecycle': "(state = 'READY' AND claim_digest IS NULL AND dispatch_intent_at IS NULL AND finished_at IS NULL AND sponsor_id IS NULL) OR (state IN ('LEASED','INTENT') AND claim_digest IS NOT NULL AND sponsor_id IS NOT NULL AND finished_at IS NULL AND ((state = 'LEASED' AND dispatch_intent_at IS NULL) OR (state = 'INTENT' AND dispatch_intent_at IS NOT NULL AND dispatch_intent_at >= claimed_at AND dispatch_intent_at < lease_expires_at))) OR (state IN ('VALIDATED_OFFLINE','CANCELED','RECONCILE','COMPLETED') AND claim_digest IS NULL AND finished_at IS NOT NULL AND (dispatch_intent_at IS NULL OR finished_at >= dispatch_intent_at) AND (state NOT IN ('VALIDATED_OFFLINE','COMPLETED') OR (sponsor_id IS NOT NULL AND generation > 0)) AND (state <> 'COMPLETED' OR dispatch_intent_at IS NOT NULL))",
}

UNRESOLVED = "state IN ('READY','LEASED','INTENT','RECONCILE','VALIDATED_OFFLINE')"

LIFECYCLE_COLUMNS = ('state', 'generation', 'claim_digest', 'claimed_at', 'lease_expires_at',
                     'dispatch_intent_at', 'finished_at', 'sponsor_id', 'subscription_id',
                     'subscription_updated_at', 'settings_updated_at')
