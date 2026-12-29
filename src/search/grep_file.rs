use std::{fs, ops::Range};

use grep_searcher::Searcher;
use ovid_native_core::{WorkControl, WorkStopped, WorkspaceEntry};

use crate::search::{
    SearchError,
    grep_matcher::{CompiledMatcher, collect_matches},
    types::{
        GrepRequest, NativeGrepContextLine, NativeGrepFileMatches, NativeGrepMatch,
        NativeGrepPosition, NativeGrepRange,
    },
};
use crate::workspace::{ReadExtent, WorkspaceError, read_content};

pub(crate) enum FileSearch {
    Binary,
    Encoding,
    Searched(NativeGrepFileMatches),
}

/// The result of the search of one walked entry.
pub(crate) enum Outcome {
    Searched(FileSearch),
    LargeSkipped,
    Deadline,
    Failed(SearchError),
}

/// Searches one entry with the matcher and the searcher of the calling worker.
pub(crate) fn search_entry(
    entry: &WorkspaceEntry,
    request: &GrepRequest,
    matcher: &CompiledMatcher,
    searcher: &mut Searcher,
    control: &WorkControl,
) -> Outcome {
    match control.check_stopped() {
        Ok(()) => (),
        Err(WorkStopped::Cancelled) => return Outcome::Failed(SearchError::Cancelled),
        Err(WorkStopped::Deadline) => return Outcome::Deadline,
    }
    if request.large_file_mode == "skip" {
        match fs::metadata(&entry.path) {
            Ok(metadata) if metadata.len() > request.max_file_bytes as u64 => {
                return Outcome::LargeSkipped;
            }
            Ok(_) => (),
            Err(error) => {
                return Outcome::Failed(SearchError::Path(format!(
                    "cannot inspect workspace path {}: {error}",
                    entry.relative
                )));
            }
        }
    }

    match search_file(entry, request, matcher, searcher, control) {
        Ok(searched) => Outcome::Searched(searched),
        Err(WorkspaceError::Cancelled) => Outcome::Failed(SearchError::Cancelled),
        Err(WorkspaceError::Deadline) => Outcome::Deadline,
        Err(WorkspaceError::Read(message)) => Outcome::Failed(SearchError::Read(format!(
            "cannot read {}: {message}",
            entry.relative
        ))),
        Err(error) => Outcome::Failed(error.into()),
    }
}

fn search_file(
    entry: &WorkspaceEntry,
    request: &GrepRequest,
    matcher: &CompiledMatcher,
    searcher: &mut Searcher,
    control: &WorkControl,
) -> Result<FileSearch, WorkspaceError> {
    let extent = ReadExtent::Prefix {
        max_bytes: request.max_file_bytes as u64,
    };
    let content = read_content(&entry.path, extent, control)?;
    if content.binary {
        return Ok(FileSearch::Binary);
    }
    let (source, searched_bytes) = match std::str::from_utf8(&content.bytes) {
        Ok(source) => (source, content.searched_bytes),
        Err(error) if !content.complete && error.error_len().is_none() => {
            let valid_bytes = &content.bytes[..error.valid_up_to()];
            let source = std::str::from_utf8(valid_bytes)
                .map_err(|_| WorkspaceError::Read("invalid UTF-8 prefix boundary".to_owned()))?;
            (source, valid_bytes.len() as u64)
        }
        Err(_) => return Ok(FileSearch::Encoding),
    };
    let collected = match matcher {
        CompiledMatcher::Rust(matcher) => {
            collect_matches(matcher, searcher, source.as_bytes(), request, control)?
        }
        CompiledMatcher::Pcre2(matcher) => {
            collect_matches(matcher, searcher, source.as_bytes(), request, control)?
        }
    };
    let retained = if collected.ranges.is_empty() {
        Vec::new()
    } else {
        let line_starts = find_line_starts(source);
        collected
            .ranges
            .iter()
            .take(request.matches_per_file)
            .map(|range| build_match(source, &line_starts, range.clone(), request))
            .collect()
    };
    let total_matches = collected.ranges.len();
    let matches_truncated = retained.len() < total_matches || !collected.is_exact;

    Ok(FileSearch::Searched((
        entry.relative.clone(),
        retained,
        total_matches,
        matches_truncated,
        collected.is_exact,
        (searched_bytes, content.total_bytes, content.complete),
    )))
}

fn build_match(
    source: &str,
    line_starts: &[usize],
    range: Range<usize>,
    request: &GrepRequest,
) -> NativeGrepMatch {
    let start_line = find_line_index(line_starts, range.start);
    let matched_end = if range.end > range.start {
        range.end - 1
    } else {
        range.start
    };
    let end_line = find_line_index(line_starts, matched_end);
    let (line_text, line_truncated) =
        build_display_line(source, line_starts, start_line, request.max_line_characters);
    let matched_lines = collect_context_lines(
        source,
        line_starts,
        start_line..end_line + 1,
        request.max_line_characters,
    );
    let context_before = collect_context_lines(
        source,
        line_starts,
        start_line.saturating_sub(request.context_before)..start_line,
        request.max_line_characters,
    );
    let context_after = collect_context_lines(
        source,
        line_starts,
        (end_line + 1)..(end_line + 1 + request.context_after).min(line_starts.len()),
        request.max_line_characters,
    );

    (
        source[range.clone()].to_owned(),
        (
            compute_position(source, line_starts, range.start),
            compute_position(source, line_starts, range.end),
        ) as NativeGrepRange,
        line_text,
        line_truncated,
        matched_lines,
        context_before,
        context_after,
    )
}

fn find_line_starts(source: &str) -> Vec<usize> {
    let mut starts = vec![0];
    starts.extend(
        source
            .bytes()
            .enumerate()
            .filter_map(|(index, byte)| (byte == b'\n').then_some(index + 1)),
    );
    starts
}

fn find_line_index(starts: &[usize], offset: usize) -> usize {
    starts
        .partition_point(|start| *start <= offset)
        .saturating_sub(1)
}

fn compute_position(source: &str, starts: &[usize], offset: usize) -> NativeGrepPosition {
    let index = find_line_index(starts, offset);
    let column = source[starts[index]..offset].chars().count() + 1;
    (index + 1, column, offset)
}

fn collect_context_lines(
    source: &str,
    starts: &[usize],
    range: Range<usize>,
    max_characters: usize,
) -> Vec<NativeGrepContextLine> {
    range
        .filter(|index| *index < starts.len())
        .map(|index| {
            let (text, truncated) = build_display_line(source, starts, index, max_characters);
            (index + 1, text, truncated)
        })
        .collect()
}

fn build_display_line(
    source: &str,
    starts: &[usize],
    index: usize,
    max_characters: usize,
) -> (String, bool) {
    let start = starts[index];
    let end = starts
        .get(index + 1)
        .copied()
        .unwrap_or(source.len())
        .saturating_sub(usize::from(starts.get(index + 1).is_some()));
    let line = source[start..end]
        .strip_suffix('\r')
        .unwrap_or(&source[start..end]);
    let mut characters = line.chars();
    let text = characters.by_ref().take(max_characters).collect::<String>();
    let truncated = characters.next().is_some();
    (text, truncated)
}
