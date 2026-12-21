use std::time::{Duration, Instant};

use ovid_native_core::Cancellation;

use crate::fff::{
    FffError,
    route::{OutsideTarget, walk_targets},
    types::{FffGrepRequest, NativeFffContextLine, NativeFffGrepMatch, NativeFffGrepResult},
};
use crate::search::{GrepRequest, NativeGrepFileMatches, NativeGrepResult, search_walk};

/// Adds the matches of the include paths outside the workspace to the page of the index search.
///
/// The outside matches follow the index matches and use absolute paths. One `file_offset` pages
/// both searches. An offset below the searchable index file count pages the index. A larger
/// offset pages the outside matching files. The outside search reads the files directly, so its
/// matches are exact and have an `unknown` Git status.
pub(crate) fn append_outside_matches(
    mut result: NativeFffGrepResult,
    outside: &[OutsideTarget],
    request: &FffGrepRequest,
    regex: bool,
    cancellation: Cancellation,
    started: Instant,
) -> Result<NativeFffGrepResult, FffError> {
    if result.9.is_some() || outside.is_empty() {
        return Ok(result);
    }
    let index_files = result.6;
    let budget = request.limit.saturating_sub(result.0.len());
    if budget == 0 {
        result.4 = "page_limit_reached".to_owned();
        result.9 = Some(index_files);
        return Ok(result);
    }

    let offset = request.file_offset.saturating_sub(index_files);
    let timeout = Duration::try_from_secs_f64(request.timeout_seconds).unwrap_or_default();
    let remaining = timeout.saturating_sub(started.elapsed());
    let search = build_search(request, regex, offset, budget, remaining, cancellation);
    let found = search_walk(&search, |visit, control| {
        walk_targets(outside, visit, control)
    })?;
    merge_outside_page(&mut result, &found, request.limit, offset);
    Ok(result)
}

fn build_search(
    request: &FffGrepRequest,
    regex: bool,
    offset: usize,
    budget: usize,
    timeout: Duration,
    cancellation: Cancellation,
) -> GrepRequest {
    GrepRequest {
        pattern: request.query.clone(),
        paths: Vec::new(),
        include_hidden: false,
        respect_gitignore: true,
        exclude_directories: Vec::new(),
        mode: if regex { "regex" } else { "literal" }.to_owned(),
        case_sensitive: !request.smart_case || request.query.chars().any(char::is_uppercase),
        multiline: false,
        file_offset: offset,
        file_limit: budget,
        matches_per_file: request.matches_per_file,
        context_before: request.context_before,
        context_after: request.context_after,
        max_file_bytes: usize::try_from(request.max_file_bytes).unwrap_or(usize::MAX),
        large_file_mode: "skip".to_owned(),
        timeout_seconds: timeout.as_secs_f64(),
        max_scan_files: usize::MAX,
        max_grep_matches: (budget + request.matches_per_file).saturating_sub(1),
        max_matches_per_file: request.matches_per_file,
        max_line_characters: usize::MAX,
        cancellation,
    }
}

fn merge_outside_page(
    result: &mut NativeFffGrepResult,
    found: &NativeGrepResult,
    limit: usize,
    offset: usize,
) {
    let (files, _, _, completion, files_searched, ..) = found;
    let mut kept = 0;
    for file in files {
        if result.0.len() >= limit {
            break;
        }
        result.0.extend(convert_file(file));
        kept += 1;
    }
    let next = if kept < files.len() {
        Some(offset + kept)
    } else {
        found.10
    };
    result.4 = match (next, completion.as_str()) {
        (None, _) => "complete",
        (Some(_), "deadline_reached") => "time_budget_reached",
        (Some(_), _) => "page_limit_reached",
    }
    .to_owned();
    result.9 = next.map(|next| result.6 + next);
    result.6 += files_searched;
    result.7 += files_searched;
    result.8 += kept;
}

fn convert_file(file: &NativeGrepFileMatches) -> Vec<NativeFffGrepMatch> {
    let mut lines: Vec<NativeFffGrepMatch> = Vec::new();
    for (_, ((line, column, start), (end_line, _, end)), text, _, _, before, after) in &file.1 {
        let prefix: usize = text.chars().take(column - 1).map(char::len_utf8).sum();
        let line_start = start - prefix;
        let shown = &text[..text.floor_char_boundary(512)];
        let end = if end_line == line {
            end - line_start
        } else {
            text.len()
        };
        let range = (prefix.min(shown.len()), end.min(shown.len()));
        let after = convert_context(after);
        match lines.last_mut() {
            Some(last) if last.1 == *line => {
                last.5.push(range);
                last.7 = after;
            }
            _ => lines.push((
                file.0.clone(),
                *line,
                prefix + 1,
                line_start as u64,
                shown.to_owned(),
                vec![range],
                convert_context(before),
                after,
                false,
                false,
                "unknown".to_owned(),
            )),
        }
    }
    lines
}

fn convert_context(lines: &[(usize, String, bool)]) -> Vec<NativeFffContextLine> {
    lines
        .iter()
        .map(|(number, text, _)| (*number, text[..text.floor_char_boundary(512)].to_owned()))
        .collect()
}
