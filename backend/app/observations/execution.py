"""Deliberate local mock execution with atomic, shared durable progression."""
from sqlalchemy import or_,select
from ..database.models import Product,UserSubscription,StockCheckAttempt
from ..database.safety import assert_permissions
from ..database.session import build_engine,build_session_factory,session_scope
from ..providers.models import ProductIdentity,OfferContext
from ..watchlist.catalog import resolve
from .mock import execute_fixture,SAFE_UNKNOWN
from .serialization import saved_observation
from ..events.storage import record_restock
from ..notifications.coordination import coordinate,lock_accounts


class CheckExecutionError(RuntimeError):
    """Safe operator error, never a raw driver/provider failure."""


def validate_target(target):
    expected={'dev':'stocktracker_v2','test':'stocktracker_v2_test'}
    if (target.name not in expected or target.database!=expected[target.name] or target.role!='stocktracker_app'
        or target.purpose!='application' or target.settings.url.host not in {'localhost','127.0.0.1','::1'}
        or target.settings.url.database!=target.database or target.settings.url.username!=target.role):
        raise CheckExecutionError('Only explicit dedicated local application targets are allowed.')


class MockCheckExecutor:
    def __init__(self,target):self.target=target

    def check_in_session(self,session,identity: ProductIdentity,context: OfferContext=OfferContext()):
        """Persist in the caller transaction; caller owns commit/rollback and success output."""
        validate_target(self.target)
        assert_permissions(session.connection(),self.target)
        fixture=resolve(identity,context)
        if fixture is None:raise CheckExecutionError("Unsupported simulated product or offer context.")
        coordinate(session)
        lookup=select(Product).where(Product.namespace==identity.namespace,
            Product.external_id==identity.product_id,Product.seller_id==context.seller_id,
            Product.delivery_region==context.delivery_region,Product.condition==context.condition)
        product=session.scalar(lookup)
        if product is not None:
            lock_accounts(session,product.id)
            product=session.scalar(lookup.where(Product.id==product.id).with_for_update(key_share=True)
                .execution_options(populate_existing=True))
        if product is None or not product.simulated or product.display_name!=fixture.name:
            raise CheckExecutionError('Existing supported simulated catalog product is required.')
        if session.scalar(select(UserSubscription.id).where(UserSubscription.product_id==product.id).limit(1)) is None:
            raise CheckExecutionError('Product is not currently tracked; no check executed.')
        base=(StockCheckAttempt.product_id==product.id,StockCheckAttempt.provider_id=='mock-stock')
        if session.scalar(select(StockCheckAttempt.id).where(StockCheckAttempt.product_id==product.id,or_(StockCheckAttempt.mock_sequence.is_(None),StockCheckAttempt.provider_id!='mock-stock')).limit(1)) is not None:
            raise CheckExecutionError('Unsequenced mock history requires operator review; no progress inferred.')
        # Read the immediately preceding persisted row before inserting the new attempt.
        previous=session.scalar(select(StockCheckAttempt).where(*base).order_by(StockCheckAttempt.mock_sequence.desc()).limit(1))
        sequence=1 if previous is None else previous.mock_sequence+1
        result=execute_fixture(fixture,sequence)
        attempt=StockCheckAttempt(product_id=product.id,provider_id='mock-stock',simulated=True,
            mock_sequence=sequence,availability=result.availability,check_started_at=result.check_started_at,
            check_completed_at=result.check_completed_at,observed_at=result.observed_at,
            error_code=None if result.error is None else result.error.code,
            error_details=None if result.error is None else SAFE_UNKNOWN,
            retryable=False if result.error is None else result.error.retryable,
            price_amount=None if result.price is None else result.price.amount,
            price_currency=None if result.price is None else result.price.currency)
        session.add(attempt);session.flush()
        record_restock(session,previous,attempt)
        saved=saved_observation(attempt)
        return saved

    def check(self,identity: ProductIdentity,context: OfferContext=OfferContext()):
        engine=None
        try:
            validate_target(self.target)
            engine=build_engine(self.target.settings)
            with engine.begin() as connection:
                with session_scope(build_session_factory(connection)) as session:
                    saved=self.check_in_session(session,identity,context)
            return saved
        except CheckExecutionError:raise
        except Exception:
            raise CheckExecutionError("Simulated check was not confirmed persisted; database/provider details withheld.") from None
        finally:
            if engine is not None:
                try:engine.dispose()
                except Exception:raise CheckExecutionError("Database cleanup failed; check outcome requires review.") from None
