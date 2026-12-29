from typing import Literal, cast

from ovid_native import _native
from ovid_native.files.models import (
    WorkspaceDiffRow,
    WorkspaceDirectoryEntry,
    WorkspaceDirectoryTreeLine,
    WorkspaceEditResult,
    WorkspaceFileChange,
    WorkspaceFileDiff,
    WorkspacePostEditSource,
    WorkspaceReadDirectoryResult,
    WorkspaceReadDirectoryTreeResult,
    WorkspaceReadFileResult,
    WorkspaceTextSerialization,
)
from ovid_native.workspace.models import WorkspaceSessionId
from ovid_native.workspace.observations import convert_receipt, convert_rendered_lines


def convert_file_read(
    native: _native.NativeWorkspaceFileRead, *, session_id: WorkspaceSessionId
) -> WorkspaceReadFileResult:
    path, receipt, lines, total_lines, complete, editable, total_bytes, observation_limit, serialization = native
    return WorkspaceReadFileResult(
        path=path,
        observation=None if receipt is None else convert_receipt(receipt, session_id=session_id),
        lines=convert_rendered_lines(lines),
        total_lines=total_lines,
        complete_presentation=complete,
        editable=editable,
        total_bytes=total_bytes,
        observation_limit=observation_limit,
        serialization=None if serialization is None else _convert_serialization(serialization),
    )


def convert_directory(native: _native.NativeWorkspaceDirectoryRead) -> WorkspaceReadDirectoryResult:
    path, entries, truncated = native
    return WorkspaceReadDirectoryResult(
        path=path,
        entries=tuple(
            WorkspaceDirectoryEntry(
                path=entry_path, kind=cast(Literal['file', 'directory', 'symlink'], kind), size=size
            )
            for entry_path, kind, size in entries
        ),
        truncated=truncated,
    )


def convert_directory_tree(native: _native.NativeWorkspaceDirectoryTreeRead) -> WorkspaceReadDirectoryTreeResult:
    path, lines, child_limit, scanned_entries, limited_directories, omitted_entries, scan_truncated = native
    return WorkspaceReadDirectoryTreeResult(
        path=path,
        lines=tuple(
            WorkspaceDirectoryTreeLine(depth=depth, name=name, kind=kind, omitted_entries=omitted)
            for depth, name, kind, omitted in lines
        ),
        child_limit=child_limit,
        scanned_entries=scanned_entries,
        limited_directories=limited_directories,
        omitted_entries=omitted_entries,
        scan_truncated=scan_truncated,
    )


def convert_edit_result[Result: WorkspaceEditResult](
    native: _native.NativeWorkspaceEditResult, result_type: type[Result], *, session_id: WorkspaceSessionId
) -> Result:
    mode, mode_generation, policy_generation, changes, posts, preflight, commit, strategy, confidence = native
    return result_type(
        mode=mode,
        mode_generation=mode_generation,
        policy_generation=policy_generation,
        changes=tuple(convert_file_change(change, session_id=session_id) for change in changes),
        post_edit_sources=tuple(_convert_post_source(post, session_id=session_id) for post in posts),
        preflight_complete=preflight,
        commit_complete=commit,
        matching_strategy=cast(Literal['exact', 'fuzzy'] | None, strategy),
        confidence=confidence,
    )


def convert_file_change(
    native: _native.NativeWorkspaceFileChange, *, session_id: WorkspaceSessionId
) -> WorkspaceFileChange:
    path, operation, destination, before, after, receipt, generation, revision, diff = native
    return WorkspaceFileChange(
        path=path,
        operation=cast(Literal['create', 'update', 'delete', 'move'], operation),
        destination=destination,
        before_sha256=before,
        after_sha256=after,
        observation=None if receipt is None else convert_receipt(receipt, session_id=session_id),
        file_generation=generation,
        revision=revision,
        diff=None if diff is None else _convert_diff(diff),
    )


def _convert_serialization(native: _native.NativeWorkspaceTextSerialization) -> WorkspaceTextSerialization:
    bom, line_ending, terminal_newline = native
    return WorkspaceTextSerialization(bom=bom, line_ending=line_ending, terminal_newline=terminal_newline)


def _convert_post_source(
    native: _native.NativeWorkspacePostEditSource, *, session_id: WorkspaceSessionId
) -> WorkspacePostEditSource:
    path, receipt, lines, complete = native
    return WorkspacePostEditSource(
        path=path,
        observation=convert_receipt(receipt, session_id=session_id),
        lines=convert_rendered_lines(lines),
        complete_presentation=complete,
    )


def _convert_diff(native: _native.NativeWorkspaceFileDiff) -> WorkspaceFileDiff:
    removed, added, rows = native
    return WorkspaceFileDiff(
        removed_lines=removed,
        added_lines=added,
        rows=tuple(WorkspaceDiffRow(kind=kind, line_number=line, text=text) for kind, line, text in rows),
    )
