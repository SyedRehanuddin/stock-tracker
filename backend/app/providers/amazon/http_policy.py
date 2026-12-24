"""Reviewed server-only policy; both executable provider entries stay disabled."""
from dataclasses import dataclass, field
from datetime import datetime
import re
from types import MappingProxyType
from typing import Protocol

from ..models import ErrorCode
from ...real_checks.domain import Claim
from .transport import CLAIR_ENDPOINT, HTTPLimits, TransportFailure, validate_destination


@dataclass(frozen=True)
class HTTPBudget(HTTPLimits):
    read_seconds: float = 45
    total_seconds: float = 60


SETTLEMENT_MARGIN_SECONDS = 15


def require_lease(claim, budget, now):
    """Capacity check only: this does NOT authorize or revalidate a fenced job."""
    if (not isinstance(claim, Claim) or type(budget) is not HTTPBudget
            or not isinstance(now, datetime) or now.utcoffset() is None
            or (claim.expires_at-now).total_seconds() < budget.total_seconds+SETTLEMENT_MARGIN_SECONDS):
        raise TransportFailure(ErrorCode.TEMPORARY_FAILURE)


@dataclass(frozen=True)
class ServerCredential:
    provider_id: str
    value: str = field(repr=False)

    def __post_init__(self):
        if (self.provider_id not in {'amazon-scraper-api', 'clair'} or type(self.value) is not str
                or not 1 <= len(self.value) <= 512 or any(not 33 <= ord(c) <= 126 for c in self.value)):
            raise ValueError('Valid server-side provider credential required')


class CredentialSource(Protocol):
    """Future secret-manager boundary. No environment/file implementation exists."""
    def resolve(self, provider_id: str) -> ServerCredential: ...


@dataclass(frozen=True)
class _ProviderContract:
    """Trusted code-owned contract; never accepted from HTTP/API configuration.

    Offline tests supply explicitly synthetic routes/header names by replacing
    the private registry. Only authoritative evidence can populate production.
    """
    provider_id: str
    endpoint: str
    auth_header: str
    auth_prefix: str

    def __post_init__(self):
        validate_destination(self.provider_id, self.endpoint, approved_endpoint=self.endpoint)
        if (not isinstance(self.auth_header, str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9-]{0,63}', self.auth_header)
                or self.auth_header.lower() in {'host','cookie','connection','content-length','transfer-encoding','accept','accept-encoding'}
                or not isinstance(self.auth_prefix, str)
                or (self.auth_prefix != '' and not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,15} ', self.auth_prefix))):
            raise ValueError('Reviewed authentication header contract required')


# There is deliberately no runtime configuration, enable flag or user URL input.
_CONTRACTS = MappingProxyType({'amazon-scraper-api': None, 'clair': None})

# Evidence: the gate review notes. Descriptor for offline contract tests only;
# deliberately NOT placed in the executable registry above. ASA is unresolved.
CLAIR_CONTRACT = _ProviderContract('clair', CLAIR_ENDPOINT, 'Authorization', 'Bearer ')


def provider_contract(provider_id):
    contract = _CONTRACTS.get(provider_id)
    if type(contract) is not _ProviderContract or contract.provider_id != provider_id:
        raise TransportFailure(ErrorCode.TEMPORARY_FAILURE)
    return contract
