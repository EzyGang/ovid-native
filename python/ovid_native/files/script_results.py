from typing import Literal

from ovid_core.models import BaseModel
from pydantic import Field

from ovid_native.workspace.evidence import WorkspaceSourceLineClaim


class EditScriptFile(BaseModel):
    operation: Literal['create', 'update', 'delete', 'move']
    path: str = Field(description='The path before the change.')
    destination: str | None = Field(description='The new path after a move.')
    tag: str | None = Field(
        description='The new tag for the next `edit` of the file. Null after a delete, '
        'or when the file is too large to edit.'
    )
    lines: tuple[WorkspaceSourceLineClaim, ...] = Field(
        description='The lines around the change, with their new line numbers. The next edit can change them.'
    )


class EditScriptResult(BaseModel):
    files: tuple[EditScriptFile, ...]
    commit_complete: bool = Field(description='False when only the changes in `files` were written.')
    fuzzy_confidence: float | None = Field(description='Set only when the old text matched approximately.')
