"""Internal R1/ORM mapping only; caller owns guarded session and transaction.

No engine/configuration, HTTP adapter, scheduler, public reader, event classifier
or notification writer is invoked here. Synthetic tests exercise this foundation.
"""
import hashlib
import json
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from ..database.models import ObservationStream, Product, StockCheckAttempt
from ..products.normalization import normalize_amazon_in_product
from ..providers.amazon.response_diagnostics import safe_asa_response_detail
from ..providers import (
    AmazonTrackingScope, ComparisonContext, CustomerRating, OfferContext,
    Price, ProductIdentity, ProductImage, ProductMetadata, ProviderError, ReferencePrice,
    ReferencePriceKind, StockResult, TrackingMode,
)

SAFE_UNKNOWN = 'No confirmed availability from provider evidence.'
MAX_SEQUENCE = 9223372036854775807


def encode_scope(scope: AmazonTrackingScope) -> str:
    if not isinstance(scope, AmazonTrackingScope):
        raise ValueError('Explicit Amazon tracking scope required')
    return 'GENERAL' if scope.mode == TrackingMode.GENERAL else 'PIN:' + scope.pin


def decode_scope(value: str) -> AmazonTrackingScope:
    if value == 'GENERAL':
        return AmazonTrackingScope(TrackingMode.GENERAL)
    if isinstance(value, str) and value.startswith('PIN:'):
        return AmazonTrackingScope(TrackingMode.PIN_SPECIFIC, value[4:])
    raise ValueError('Unsupported stored Amazon scope')


def _offer_key(context: OfferContext) -> str:
    # Preserve existing opaque offer selectors without adding seller metadata.
    value = json.dumps([context.seller_id, context.condition], separators=(',', ':'), ensure_ascii=True)
    return hashlib.sha256(value.encode('utf-8')).hexdigest()


def tracking_product(identity: ProductIdentity, context: OfferContext, display_name: str) -> Product:
    """Construct, do not insert, a product with explicit delivery scope.

    The existing delivery_region column stores GENERAL/PIN:<six digits> for this
    private mapping only. Legacy/mock regions remain untouched and retain their
    original NULL-aware uniqueness semantics. This constructor grants no admission.
    """
    if (not isinstance(identity, ProductIdentity) or identity.namespace != 'amazon-in'
            or normalize_amazon_in_product(identity.product_id).identity != identity):
        raise ValueError('Canonical Amazon India identity required')
    if not isinstance(context, OfferContext):
        raise ValueError('Typed offer context required')
    if not isinstance(display_name, str) or not 1 <= len(display_name.strip()) <= 512:
        raise ValueError('A bounded explicit display name is required')
    return Product(namespace=identity.namespace, external_id=identity.product_id,
        seller_id=context.seller_id, condition=context.condition,
        delivery_region=encode_scope(context.tracking), display_name=display_name.strip(), simulated=False)


def _context(product: Product) -> OfferContext:
    if product.namespace != 'amazon-in' or product.simulated is not False:
        raise ValueError('Existing real Amazon tracking product required')
    return OfferContext(seller_id=product.seller_id, condition=product.condition,
                        tracking=decode_scope(product.delivery_region))


def ensure_tracking_stream(session, product: Product, provider_id: str, baseline_version: str) -> ObservationStream:
    """Establish only an empty comparison partition; never assert delivery/evidence.

    Caller holds the product lock and owns the transaction/authorization. Reused
    by evidence persistence and legitimate dormant onboarding.
    """
    context = _context(product)
    identity = ProductIdentity(product.namespace, product.external_id)
    if normalize_amazon_in_product(identity.product_id).identity != identity or provider_id == 'mock-stock':
        raise ValueError('Canonical real provider identity required')
    ComparisonContext(provider_id, context.tracking, None, baseline_version)
    key, scope = _offer_key(context), encode_scope(context.tracking)
    session.execute(insert(ObservationStream).values(product_id=product.id,
        namespace=identity.namespace, external_id=identity.product_id,
        tracking_context=scope, simulated=False, provider_id=provider_id,
        offer_seller_id=context.seller_id, offer_condition=context.condition,
        offer_key=key, baseline_version=baseline_version).on_conflict_do_nothing(
            constraint='uq_observation_streams_context'))
    stream = session.scalar(select(ObservationStream).where(
        ObservationStream.product_id == product.id, ObservationStream.provider_id == provider_id,
        ObservationStream.tracking_context == scope, ObservationStream.offer_key == key,
        ObservationStream.baseline_version == baseline_version))
    if stream is None or stream.offer_seller_id != context.seller_id or stream.offer_condition != context.condition:
        raise ValueError('Stored stream offer semantics do not match requested context')
    return stream


def save_observation(session, product_id: UUID, result: StockResult) -> StockCheckAttempt:
    """Append R1 evidence atomically without committing or generating events.

    Product locking serializes sequence allocation across workers. There is no
    external I/O to hold these locks open. Caller must roll back on failure.
    Future dispatch/fencing belongs outside this offline persistence primitive.
    """
    if not isinstance(result, StockResult) or result.simulated or result.comparison is None:
        raise ValueError('Explicit real comparison evidence required')
    if result.provider_id == 'mock-stock':
        raise ValueError('Mock provider cannot identify real evidence')
    if result.product_name is not None and len(result.product_name) > 512:
        raise ValueError('Source product name exceeds storage bounds')
    metadata = result.metadata
    if metadata and metadata.rating and metadata.rating.ratings_count is not None:
        if metadata.rating.ratings_count > MAX_SEQUENCE:
            raise ValueError('Ratings count exceeds storage bounds')
    product = session.scalar(select(Product).where(Product.id == product_id).with_for_update()
                             .execution_options(populate_existing=True))
    if product is None:
        raise ValueError('Existing tracking product required')
    context = _context(product)
    result.validate_request(ProductIdentity(product.namespace, product.external_id), context)
    scope = encode_scope(context.tracking)
    stream = ensure_tracking_stream(session, product, result.provider_id, result.comparison.baseline_version)
    previous = session.scalar(select(StockCheckAttempt).where(StockCheckAttempt.stream_id == stream.id)
                              .order_by(StockCheckAttempt.stream_sequence.desc()).limit(1))
    sequence = 1 if previous is None else previous.stream_sequence + 1
    if sequence > MAX_SEQUENCE:
        raise ValueError('Observation sequence requires review')
    if previous is not None and (result.check_started_at < previous.check_started_at
                                or result.check_completed_at < previous.check_completed_at):
        raise ValueError('Out-of-order attempt cannot advance the observation stream')
    reference = metadata.reference_price if metadata else None
    rating = metadata.rating if metadata else None
    row = StockCheckAttempt(product_id=product.id, provider_id=result.provider_id, simulated=False,
        stream_id=stream.id, stream_sequence=sequence, tracking_context=scope,
        verified_pin=result.comparison.verified_pin, source_product_name=result.product_name,
        availability=result.availability, check_started_at=result.check_started_at,
        check_completed_at=result.check_completed_at, observed_at=result.observed_at,
        error_code=result.error.code if result.error else None,
        error_details=(safe_asa_response_detail(result.provider_id,result.error.message) or SAFE_UNKNOWN) if result.error else None,
        retryable=result.error.retryable if result.error else False,
        price_amount=result.price.amount if result.price else None,
        price_currency=result.price.currency if result.price else None,
        image_url=metadata.image.url if metadata and metadata.image else None,
        reference_price_amount=reference.price.amount if reference else None,
        reference_price_currency=reference.price.currency if reference else None,
        reference_price_kind=reference.kind.value if reference else None,
        customer_rating=rating.value if rating else None,
        ratings_count=rating.ratings_count if rating else None)
    session.add(row)
    session.flush()
    return row


def restore_observation(row: StockCheckAttempt, stream: ObservationStream, product: Product) -> StockResult:
    """Revalidate saved evidence as R1 types; not an owner-facing read service."""
    current_context = _context(product)
    context = OfferContext(seller_id=stream.offer_seller_id, condition=stream.offer_condition,
                           tracking=decode_scope(stream.tracking_context))
    if (row.stream_id != stream.id or row.product_id != product.id or stream.product_id != product.id
            or row.provider_id != stream.provider_id or row.tracking_context != stream.tracking_context
            or stream.namespace != product.namespace or stream.external_id != product.external_id
            or stream.tracking_context != encode_scope(current_context.tracking) or stream.offer_key != _offer_key(context)
            or row.simulated or stream.simulated):
        raise ValueError('Stored observation provenance does not match its product and stream')
    image = ProductImage(row.image_url) if row.image_url is not None else None
    reference = (ReferencePrice(Price(row.reference_price_amount, row.reference_price_currency, False),
                                ReferencePriceKind(row.reference_price_kind))
                 if row.reference_price_amount is not None else None)
    rating = (CustomerRating(row.customer_rating, row.ratings_count)
              if row.customer_rating is not None or row.ratings_count is not None else None)
    metadata = ProductMetadata(image, reference, rating) if any((image, reference, rating)) else None
    return StockResult(identity=ProductIdentity(stream.namespace, stream.external_id), context=context,
        provider_id=stream.provider_id, simulated=False, product_name=row.source_product_name,
        availability=row.availability, check_started_at=row.check_started_at,
        check_completed_at=row.check_completed_at, observed_at=row.observed_at,
        error=ProviderError(row.error_code, SAFE_UNKNOWN, row.retryable) if row.error_code else None,
        price=Price(row.price_amount, row.price_currency, False) if row.price_amount is not None else None,
        comparison=ComparisonContext(stream.provider_id, context.tracking, row.verified_pin, stream.baseline_version),
        metadata=metadata)
