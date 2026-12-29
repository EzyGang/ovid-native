use std::time::{Duration, Instant};

use ovid_native_core::{Cancellation, WorkCompletion};

use crate::fff::{
    FffError,
    route::{OutsideTarget, walk_targets},
    types::{FffGrepMatch, FffGrepOptions, FffGrepResult},
};
use crate::search::{GrepFileMatches, GrepLine, GrepRequest, GrepResult, search_walk};

/// Adds the matches of the include paths outside the workspace to the page of the index search.
///
/// `pattern` holds the text and `true` for a regular expression. The outside matches follow the
/// index matches and use absolute paths. One `file_offset` pages both searches. An offset below
/// the searchable index file count pages the index. A larger offset pages the outside matching
/// files. The outside search reads the files directly, so its matches are exact and have an
/// `unknown` Git status.
pub(crate) fn append_outside_matches(
    mut page: FffGrepResult,
    outside: &[OutsideTarget],
    pattern: (&str, bool),
    options: &FffGrepOptions,
    cancellation: &Cancellation,
    started: Instant,
) -> Result<FffGrepResult, FffError> {
    if page.next_file_offset.is_some() || outside.is_empty() {
        return Ok(page);
    }
    let index_files = page.filtered_files;
    let budget = options.limit.saturating_sub(page.matches.len());
    if budget == 0 {
        page.completion = "page_limit_reached";
        page.next_file_offset = Some(index_files);
        return Ok(page);
    }

    let (text, regex) = pattern;
    let offset = options.file_offset.saturating_sub(index_files);
    let timeout = Duration::try_from_secs_f64(options.timeout_seconds).unwrap_or_default();
    let search = GrepRequest {
        pattern: text.to_owned(),
        paths: Vec::new(),
        include_hidden: false,
        respect_gitignore: true,
        exclude_directories: Vec::new(),
        mode: if regex { "regex" } else { "literal" }.to_owned(),
        case_sensitive: !options.smart_case || text.chars().any(char::is_uppercase),
        multiline: false,
        file_offset: offset,
        file_limit: budget,
        matches_per_file: options.matches_per_file,
        context_before: options.context_before,
        context_after: options.context_after,
        max_file_bytes: usize::try_from(options.max_file_bytes).unwrap_or(usize::MAX),
        large_file_mode: "skip".to_owned(),
        timeout_seconds: timeout.saturating_sub(started.elapsed()).as_secs_f64(),
        max_scan_files: usize::MAX,
        max_grep_matches: (budget + options.matches_per_file).saturating_sub(1),
        max_matches_per_file: options.matches_per_file,
        max_line_characters: usize::MAX,
        cancellation: cancellation.clone(),
    };
    let found = search_walk(&search, |visit, control| {
        walk_targets(outside, visit, control)
    })?;
    merge_outside_page(&mut page, found, options.limit, offset);
    Ok(page)
}

fn merge_outside_page(page: &mut FffGrepResult, found: GrepResult, limit: usize, offset: usize) {
    let found_files = found.files.len();
    let mut kept = 0;
    for file in found.files {
        if page.matches.len() >= limit {
            break;
        }
        page.matches.extend(convert_file(file));
        kept += 1;
    }
    let next = if kept < found_files {
        Some(offset + kept)
    } else {
        found.next_file_offset
    };
    page.completion = match (next, found.completion) {
        (None, _) => "complete",
        (Some(_), WorkCompletion::DeadlineReached) => "time_budget_reached",
        (Some(_), _) => "page_limit_reached",
    };
    page.next_file_offset = next.map(|next| page.filtered_files + next);
    page.filtered_files += found.files_searched;
    page.files_searched += found.files_searched;
    page.files_with_matches += kept;
}

/// Joins the matches of one line, because FFF returns each matching line once with all its ranges.
fn convert_file(file: GrepFileMatches) -> Vec<FffGrepMatch> {
    let mut lines: Vec<FffGrepMatch> = Vec::new();
    for matched in file.matches {
        let text = &matched.line_text;
        let (start, end) = (matched.range.start, matched.range.end);
        let prefix: usize = text
            .chars()
            .take(start.column - 1)
            .map(char::len_utf8)
            .sum();
        let line_start = start.byte_offset - prefix;
        let shown = cut_text(text);
        let line_end = if end.line == start.line {
            end.byte_offset - line_start
        } else {
            text.len()
        };
        let range = (prefix.min(shown.len()), line_end.min(shown.len()));
        let context_after = convert_context(&matched.context_after);
        match lines.last_mut() {
            Some(last) if last.line_number == start.line => {
                last.ranges.push(range);
                last.context_after = context_after;
            }
            _ => lines.push(FffGrepMatch {
                path: file.path.clone(),
                line_number: start.line,
                column: prefix + 1,
                byte_offset: line_start as u64,
                line_text: shown.to_owned(),
                ranges: vec![range],
                context_before: convert_context(&matched.context_before),
                context_after,
                approximate: false,
                is_definition: false,
                git_status: "unknown",
            }),
        }
    }
    lines
}

fn convert_context(lines: &[GrepLine]) -> Vec<(usize, String)> {
    lines
        .iter()
        .map(|line| (line.number, cut_text(&line.text).to_owned()))
        .collect()
}

/// Returns at most the 512 bytes that FFF shows of a line.
fn cut_text(text: &str) -> &str {
    &text[..text.floor_char_boundary(512)]
}
