"""Bounded keyset positions for events, distinct from observation cursors."""
import base64,re
from typing import Literal
from uuid import UUID
from pydantic import BaseModel,ConfigDict,Field


class CursorError(ValueError):pass


class EventCursor(BaseModel):
    model_config=ConfigDict(extra='forbid',hide_input_in_errors=True)
    version: Literal[1]=1
    kind: Literal['stock-events']='stock-events'
    product_id: UUID
    sequence: int=Field(ge=1,le=9223372036854775807)
    event_id: UUID


def encode_cursor(value):return base64.urlsafe_b64encode(value.model_dump_json().encode()).decode().rstrip('=')


def decode_cursor(raw):
    try:
        if not isinstance(raw,str) or not 1<=len(raw)<=512 or not re.fullmatch(r'[A-Za-z0-9_-]+',raw):raise ValueError
        data=base64.b64decode(raw+'='*((-len(raw))%4),altchars=b'-_',validate=True)
        return EventCursor.model_validate_json(data,strict=True)
    except Exception:raise CursorError('Invalid event cursor.') from None
