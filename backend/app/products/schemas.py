"""Syntax evidence using the existing provider-neutral identity contract."""
from dataclasses import dataclass, field
from typing import Literal

from ..providers.models import ProductIdentity


@dataclass(frozen=True)
class NormalizedProductIdentity:
    identity: ProductIdentity
    canonical_url: str
    input_type: Literal['asin', 'url']
    validation_status: Literal['syntax_only'] = field(default='syntax_only', init=False)
    verified_product: Literal[False] = field(default=False, init=False)
    monitoring_enabled: Literal[False] = field(default=False, init=False)
