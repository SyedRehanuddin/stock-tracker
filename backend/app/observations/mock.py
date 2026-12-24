"""Execute a committed-position suffix using the unchanged Day 3 provider."""
from dataclasses import replace
from ..providers.base import utc_now
from ..providers.mock import MockStockProvider
from ..providers.models import Availability,ErrorCode,ProviderError,StockResult

SAFE_UNKNOWN='[SIMULATED] No confirmed availability from the provider.'


def execute_fixture(fixture,sequence: int,*,clock=utc_now) -> StockResult:
    if type(sequence) is not int or not 1 <= sequence <= 9223372036854775807:
        raise ValueError('A positive bounded mock sequence is required.')
    started=clock()
    try:
        position=min(sequence-1,len(fixture.steps)-1)
        provider=MockStockProvider([replace(fixture,steps=fixture.steps[position:])],clock=clock)
        result=provider.check(fixture.identity,fixture.context)
        if not isinstance(result,StockResult):raise ValueError('Invalid provider result')
        if result.identity!=fixture.identity or result.context!=fixture.context or result.provider_id!='mock-stock' or not result.simulated:
            raise ValueError('Mismatched provider result')
        if result.error is not None:
            return replace(result,error=ProviderError(result.error.code,SAFE_UNKNOWN,result.error.retryable))
        return result
    except Exception:
        completed=clock()
        # A backwards clock cannot safely satisfy the established storage contract.
        if completed<started:raise ValueError('Local check clock is inconsistent.') from None
        return StockResult(identity=fixture.identity,context=fixture.context,provider_id='mock-stock',
            simulated=True,product_name=fixture.name,availability=Availability.UNKNOWN,
            check_started_at=started,check_completed_at=completed,observed_at=None,
            error=ProviderError(ErrorCode.TEMPORARY_FAILURE,SAFE_UNKNOWN,True))
