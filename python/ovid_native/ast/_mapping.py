from typing import cast

from ovid_native import _native
from ovid_native.ast.models import (
    AstCapture,
    AstChange,
    AstFileChange,
    AstIssue,
    AstIssueKind,
    AstLanguageInfo,
    AstMatch,
    AstPosition,
    AstRange,
    AstSearchResult,
)
from ovid_native.workspace.evidence import WorkspaceSourceLineClaim


def convert_language_info(value: _native.NativeAstLanguageInfo) -> AstLanguageInfo:
    identifier, aliases, extensions = value
    return AstLanguageInfo(identifier=identifier, aliases=tuple(aliases), extensions=tuple(extensions))


def convert_search_result(value: _native.NativeAstSearchResult) -> AstSearchResult:
    matches, total_matches, files_searched, files_with_matches, unsupported_files, truncated, issues = value
    return AstSearchResult(
        matches=tuple(_convert_match(item) for item in matches),
        total_matches=total_matches,
        files_searched=files_searched,
        files_with_matches=files_with_matches,
        unsupported_files=unsupported_files,
        truncated=truncated,
        issues=tuple(convert_issue(item) for item in issues),
    )


def convert_changes(values: list[_native.NativeAstChange]) -> tuple[AstChange, ...]:
    return tuple(_convert_change(value) for value in values)


def convert_file_changes(values: list[_native.NativeAstFileChange]) -> tuple[AstFileChange, ...]:
    return tuple(_convert_file_change(value) for value in values)


def convert_issues(values: list[_native.NativeAstIssue]) -> tuple[AstIssue, ...]:
    return tuple(convert_issue(value) for value in values)


def convert_issue(value: _native.NativeAstIssue) -> AstIssue:
    path, language, kind, message = value
    return AstIssue(path=path, language=language, kind=cast('AstIssueKind', kind), message=message)


def _convert_position(value: _native.NativeAstPosition) -> AstPosition:
    line, column, byte_offset = value
    return AstPosition(line=line, column=column, byte_offset=byte_offset)


def _convert_range(value: _native.NativeAstRange) -> AstRange:
    start, end = value
    return AstRange(start=_convert_position(start), end=_convert_position(end))


def _convert_capture(value: _native.NativeAstCapture) -> AstCapture:
    name, text, capture_range = value
    return AstCapture(name=name, text=text, range=None if capture_range is None else _convert_range(capture_range))


def _convert_match(value: _native.NativeAstMatch) -> AstMatch:
    path, language, text, match_range, captures, source_lines = value
    return AstMatch(
        path=path,
        language=language,
        text=text,
        range=_convert_range(match_range),
        captures=tuple(_convert_capture(capture) for capture in captures),
        source_lines=tuple(
            WorkspaceSourceLineClaim(line_number=line_number, text=line) for line_number, line in source_lines
        ),
    )


def _convert_change(value: _native.NativeAstChange) -> AstChange:
    path, language, before, after, change_range = value
    return AstChange(path=path, language=language, before=before, after=after, range=_convert_range(change_range))


def _convert_file_change(value: _native.NativeAstFileChange) -> AstFileChange:
    path, original_sha256, updated_sha256, replacements = value
    return AstFileChange(
        path=path,
        original_sha256=original_sha256,
        updated_sha256=updated_sha256,
        replacements=replacements,
    )
