"""Public inputs contain neither Telegram identifiers nor ownership claims."""
from pydantic import BaseModel,ConfigDict,StrictBool


class EmptyInput(BaseModel):
    model_config=ConfigDict(extra='forbid')


class ConsentInput(EmptyInput):
    enabled: StrictBool
