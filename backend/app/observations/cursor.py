"""Validated, product-scoped keyset cursors; never an authorization credential."""
import base64
import re
from typing import Literal
from uuid import UUID
from pydantic import AwareDatetime,BaseModel,ConfigDict,Field


class CursorError(ValueError):pass


class Cursor(BaseModel):
    model_config=ConfigDict(extra='forbid',hide_input_in_errors=True)
    version: Literal[1]=1
    product_id: UUID
    sequence: int | None=Field(ge=1,le=9223372036854775807)
    started_at: AwareDatetime
    attempt_id: UUID


def encode_cursor(value: Cursor) -> str:
    return base64.urlsafe_b64encode(value.model_dump_json().encode()).decode().rstrip('=')


def decode_cursor(value: str) -> Cursor:
    try:
        if not isinstance(value,str) or not 1<=len(value)<=512 or not re.fullmatch(r'[A-Za-z0-9_-]+',value):raise ValueError
        data=base64.b64decode(value+'='*((-len(value))%4),altchars=b'-_',validate=True)
        return Cursor.model_validate_json(data,strict=True)
    except Exception:
        raise CursorError('Invalid history cursor.') from None
