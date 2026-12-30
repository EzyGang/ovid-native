import re
from collections.abc import Sequence

from ovid_core.redaction import SecretRedactor

from ovid_native.files.byte_reads import WorkspaceBytesReadRequest
from ovid_native.files.hashline import parse_hashline
from ovid_native.files.models import (
    ApplyPatchEditRequest,
    HashlineEditRequest,
    PatchEditRequest,
    ReplaceEditRequest,
    WorkspaceWriteRequest,
)
from ovid_native.workspace.errors import WorkspaceError
from ovid_native.workspace.models import WorkspaceFilesProvider
from ovid_native.workspace.secret_labels import reject_new_secret_label


type EditArguments = ApplyPatchEditRequest | HashlineEditRequest | PatchEditRequest | ReplaceEditRequest
type WriteArguments = EditArguments | WorkspaceWriteRequest


async def reject_secret_labels(
    redactor: SecretRedactor, provider: WorkspaceFilesProvider, arguments: WriteArguments
) -> None:
    """Refuse a `write` or `edit` call that would put the label of a secret in a file that does not contain it."""
    for path, text in _list_new_texts(arguments):
        if redactor.find_label(text) is not None:
            current = await _read_current_text(provider, path)
            reject_new_secret_label(redactor, text, current=current, place=path)


def _list_new_texts(arguments: WriteArguments) -> Sequence[tuple[str, str]]:
    """Return each path with the text that the call adds. A context row of a patch only finds a place in the file."""
    if isinstance(arguments, WorkspaceWriteRequest):
        return [(arguments.path, arguments.content)]
    if isinstance(arguments, ReplaceEditRequest):
        return [(arguments.path, arguments.new_string)]
    if isinstance(arguments, PatchEditRequest):
        return [(arguments.path, _join_added_rows(edit.diff or '')) for edit in arguments.edits]
    if isinstance(arguments, ApplyPatchEditRequest):
        text = _normalize_line_ends(arguments.input)
        _, *parts = re.split(r'^\*\*\* (?:Add|Update) File: (.+)$', text, flags=re.MULTILINE)
        return [(path, _join_added_rows(body)) for path, body in zip(parts[::2], parts[1::2], strict=True)]

    return [
        (path, '\n'.join(row for operation in operations for row in operation[5]))
        for path, _, operations in parse_hashline(arguments.input)
    ]


async def _read_current_text(provider: WorkspaceFilesProvider, path: str) -> str:
    try:
        content = await provider.read_bytes(WorkspaceBytesReadRequest(path=path, max_bytes=67_108_864))
    except WorkspaceError:
        # Without the present text, no label counts as a part of the file.
        return ''
    return content.data.decode(errors='replace')


def _join_added_rows(diff: str) -> str:
    return '\n'.join(row[1:] for row in _normalize_line_ends(diff).split('\n') if row.startswith('+'))


def _normalize_line_ends(text: str) -> str:
    return text.replace('\r\n', '\n').replace('\r', '\n')
