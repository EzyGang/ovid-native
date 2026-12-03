from ovid_core.models import BaseModel
from pydantic import Field


class WorkspaceBytesReadRequest(BaseModel):
    """Read the bytes of one workspace file without an observation.

    A complete read rejects a file over `max_bytes`. A `prefix` read returns at most the first `max_bytes` bytes.
    """

    path: str = Field(min_length=1)
    max_bytes: int = Field(ge=0)
    prefix: bool = False


class WorkspaceBytesReadResult(BaseModel):
    path: str
    data: bytes
    size: int = Field(ge=0)
