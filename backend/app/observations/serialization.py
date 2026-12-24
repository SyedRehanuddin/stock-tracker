"""Read only safe typed fields; legacy error text is never exposed."""
from ..auth.service import AuthFailure
from .mock import SAFE_UNKNOWN
from .schemas import Observation,SavedError,SavedPrice


def saved_observation(row):
    if row.provider_id!='mock-stock' or not row.simulated:
        raise AuthFailure(503,'Saved simulated observation is inconsistent.')
    return Observation(id=row.id,sequence=row.mock_sequence,availability=row.availability,
        check_started_at=row.check_started_at,check_completed_at=row.check_completed_at,
        observed_at=row.observed_at,error=None if row.error_code is None else SavedError(
            code=row.error_code,message=SAFE_UNKNOWN,retryable=row.retryable),
        price=None if row.price_amount is None else SavedPrice(amount=row.price_amount,currency=row.price_currency))
