from collections.abc import Mapping, Sequence
from contextlib import suppress

from pydantic import JsonValue

from ovid_native import _native
from ovid_native.files.hashline import parse_hashline
from ovid_native.workspace.errors import WorkspacePatchError


def list_written_paths(arguments: Mapping[str, JsonValue]) -> tuple[str, ...] | None:
    """Return each path that a `write` or `edit` call can create, change, move, or delete, in every `EditMode`.

    A move gives its source and its destination. The paths keep the text of the call. The file tools read each `\\` in
    them as `/`, and they remove each `..` of an absolute path as text, before they follow symbolic links.
    The result can have paths of a call that the tool rejects, but it never omits a path that the tool writes.
    `None` means that the call does not show its paths, so an approval rule must not treat it as a call without paths.
    """
    # The edit requests forbid extra fields, so a call with the fields of two edit modes writes nothing.
    match arguments:
        case {'input': str() as text}:
            paths = _list_input_paths(text)
        case {'path': str() as path, 'edits': list() as edits}:
            destinations = [edit.get('destination') for edit in edits if isinstance(edit, dict)]
            paths = [path, *(destination for destination in destinations if isinstance(destination, str))]
        case {'path': str() as path}:
            paths = [path]
        case _:
            return None

    return tuple(paths) or None


def _list_input_paths(text: str) -> Sequence[str]:
    # No text is valid in both formats, so the order of the parsers does not change the result.
    with suppress(WorkspacePatchError):
        return [
            path
            for section_path, _, operations in parse_hashline(text)
            for path in (section_path, *(destination for *_, destination in operations if destination is not None))
        ]
    with suppress(_native.NativeWorkspacePatchError):
        return _native.list_workspace_patch_paths(text)
    return ()
