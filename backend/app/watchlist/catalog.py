"""Read-only adapter over Day 3 fixtures; never check or advance stock scripts."""
from ..providers.mock import _default_products
from ..providers.models import OfferContext,ProductIdentity
from .schemas import CatalogItem,ContextInput


def catalog() -> list[CatalogItem]:
    return [CatalogItem(namespace=p.identity.namespace,product_id=p.identity.product_id,
        display_name=p.name,context=ContextInput(seller_id=p.context.seller_id,
        delivery_region=p.context.delivery_region,condition=p.context.condition))
        for p in sorted(_default_products(),key=lambda p:(p.identity.namespace,p.identity.product_id))]


def resolve(identity: ProductIdentity,context: OfferContext):
    return next((p for p in _default_products() if p.identity==identity and p.context==context),None)
