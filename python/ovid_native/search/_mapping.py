from datetime import UTC, datetime
from typing import cast

from ovid_native import _native
from ovid_native.search.models import (
    GlobFileType,
    GlobMatch,
    GlobResult,
    GrepContextLine,
    GrepFileCoverage,
    GrepFileMatches,
    GrepMatch,
    GrepPosition,
    GrepRange,
    GrepRegexEngine,
    GrepResult,
    SearchCompletion,
)


def convert_glob_result(value: _native.NativeGlobResult) -> GlobResult:
    matches, completion, scanned_entries, skipped_entries, truncated = value
    return GlobResult(
        matches=tuple(_convert_glob_match(match) for match in matches),
        completion=cast('SearchCompletion', completion),
        scanned_entries=scanned_entries,
        skipped_entries=skipped_entries,
        truncated=truncated,
    )


def convert_grep_result(value: _native.NativeGrepResult) -> GrepResult:
    (
        files,
        pattern_engine,
        interpreted_as_literal,
        completion,
        files_searched,
        files_with_matches,
        files_with_matches_exact,
        skipped_binary_files,
        skipped_encoding_files,
        skipped_large_files,
        next_file_offset,
        truncated,
    ) = value

    return GrepResult(
        files=tuple(_convert_grep_file(file) for file in files),
        pattern_engine=cast('GrepRegexEngine', pattern_engine),
        interpreted_as_literal=interpreted_as_literal,
        completion=cast('SearchCompletion', completion),
        files_searched=files_searched,
        files_with_matches=files_with_matches,
        files_with_matches_exact=files_with_matches_exact,
        skipped_binary_files=skipped_binary_files,
        skipped_encoding_files=skipped_encoding_files,
        skipped_large_files=skipped_large_files,
        next_file_offset=next_file_offset,
        truncated=truncated,
    )


def _convert_glob_match(value: _native.NativeGlobMatch) -> GlobMatch:
    path, file_type, size, modified_at = value

    return GlobMatch(
        path=path,
        file_type=cast('GlobFileType', file_type),
        size=size,
        modified_at=None if modified_at is None else datetime.fromtimestamp(modified_at, tz=UTC),
    )


def _convert_grep_file(value: _native.NativeGrepFileMatches) -> GrepFileMatches:
    path, matches, total_matches, matches_truncated, total_matches_exact, coverage = value
    searched_bytes, total_bytes, complete = coverage

    return GrepFileMatches(
        path=path,
        matches=tuple(_convert_grep_match(match) for match in matches),
        total_matches=total_matches,
        matches_truncated=matches_truncated,
        total_matches_exact=total_matches_exact,
        coverage=GrepFileCoverage(searched_bytes=searched_bytes, total_bytes=total_bytes, complete=complete),
    )


def _convert_grep_match(value: _native.NativeGrepMatch) -> GrepMatch:
    text, match_range, line_text, line_truncated, matched_lines, context_before, context_after = value

    return GrepMatch(
        text=text,
        range=_convert_grep_range(match_range),
        line_text=line_text,
        line_truncated=line_truncated,
        matched_lines=tuple(_convert_context_line(line) for line in matched_lines),
        context_before=tuple(_convert_context_line(line) for line in context_before),
        context_after=tuple(_convert_context_line(line) for line in context_after),
    )


def _convert_grep_range(value: _native.NativeGrepRange) -> GrepRange:
    start, end = value
    return GrepRange(start=_convert_position(start), end=_convert_position(end))


def _convert_position(value: _native.NativeGrepPosition) -> GrepPosition:
    line, column, byte_offset = value
    return GrepPosition(line=line, column=column, byte_offset=byte_offset)


def _convert_context_line(value: _native.NativeGrepContextLine) -> GrepContextLine:
    line_number, text, truncated = value
    return GrepContextLine(line_number=line_number, text=text, truncated=truncated)
