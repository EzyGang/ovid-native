use std::fs;
use std::ops::{Range, RangeInclusive};

use grep_searcher::Searcher;
use ovid_native_core::{WorkControl, WorkStopped, WorkspaceEntry};

use crate::line_index::LineIndex;
use crate::search::{
    SearchError,
    grep_matcher::{CompiledMatcher, collect_matches},
    types::{GrepCoverage, GrepFileMatches, GrepLine, GrepMatch, GrepRequest},
};
use crate::workspace::{ReadExtent, WorkspaceError, read_content};

pub(crate) enum FileSearch {
    Binary,
    Encoding,
    Searched(GrepFileMatches),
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
        let lines = LineIndex::new(source);
        collected
            .ranges
            .iter()
            .take(request.matches_per_file)
            .map(|range| build_match(source, &lines, range.clone(), request))
            .collect()
    };
    let total_matches = collected.ranges.len();

    Ok(FileSearch::Searched(GrepFileMatches {
        path: entry.relative.clone(),
        matches_truncated: retained.len() < total_matches || !collected.is_exact,
        matches: retained,
        total_matches,
        total_matches_exact: collected.is_exact,
        coverage: GrepCoverage {
            searched_bytes,
            total_bytes: content.total_bytes,
            complete: content.complete,
        },
    }))
}

fn build_match(
    source: &str,
    lines: &LineIndex<'_>,
    range: Range<usize>,
    request: &GrepRequest,
) -> GrepMatch {
    let start = lines.find_line_number(range.start);
    let end = lines.find_line_number(range.end.saturating_sub(1).max(range.start));
    let first_before = start.saturating_sub(request.context_before).max(1);
    let last_after = end.saturating_add(request.context_after);
    let collect_lines = |numbers: RangeInclusive<usize>| {
        numbers
            .map_while(|number| {
                let line = lines.get_line(number)?;
                Some(cut_line(number, line, request.max_line_characters))
            })
            .collect::<Vec<_>>()
    };
    let matched_lines = collect_lines(start..=end);
    let (line_text, line_truncated) = matched_lines
        .first()
        .map_or((String::new(), false), |line| {
            (line.text.clone(), line.truncated)
        });

    GrepMatch {
        text: source[range.clone()].to_owned(),
        range: lines.locate(range),
        line_text,
        line_truncated,
        matched_lines,
        context_before: collect_lines(first_before..=start - 1),
        context_after: collect_lines(end + 1..=last_after),
    }
}

/// Returns the text of a line without its line ending, with at most `max_characters`.
fn cut_line(number: usize, line: &str, max_characters: usize) -> GrepLine {
    let line = line.strip_suffix('\n').unwrap_or(line);
    let line = line.strip_suffix('\r').unwrap_or(line);
    let mut characters = line.chars();
    GrepLine {
        number,
        text: characters.by_ref().take(max_characters).collect(),
        truncated: characters.next().is_some(),
    }
}
