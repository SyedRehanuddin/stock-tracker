"""Opaque lease capability, never a credential or permission to send HTTP."""
from dataclasses import dataclass, field
from datetime import datetime
import re
from uuid import UUID

MAX_GENERATION = 9223372036854775807


@dataclass(frozen=True)
class Claim:
    job_id: UUID
    stream_id: UUID
    request_id: UUID
    generation: int
    token: str = field(repr=False)
    expires_at: datetime

    def __post_init__(self):
        if not all(isinstance(value, UUID) for value in (self.job_id, self.stream_id, self.request_id)):
            raise ValueError('Typed job, stream and request identities required')
        if type(self.generation) is not int or not 1 <= self.generation <= MAX_GENERATION:
            raise ValueError('Bounded positive fencing generation required')
        if not isinstance(self.token, str) or not re.fullmatch(r'[A-Za-z0-9_-]{43}', self.token):
            raise ValueError('Opaque claim capability required')
        if not isinstance(self.expires_at, datetime) or self.expires_at.utcoffset() is None:
            raise ValueError('Aware lease expiry required')
