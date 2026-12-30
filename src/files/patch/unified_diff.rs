use std::collections::HashSet;
use std::ops::Range;

use ovid_native_core::{LineRange, NormalizedText, normalize_line_endings};

use crate::files::line_endings::LineEndings;
use crate::files::text_similarity::find_similar_window;
use crate::workspace::WorkspaceError;

/// The result of a diff that is not on the disk yet.
pub(super) struct AppliedDiff {
    pub source: String,
    pub bytes: Vec<u8>,
    /// The old lines that the agent must know.
    pub required: HashSet<usize>,
    /// The new lines to show.
    pub shown: LineRange,
}

/// The rows of one hunk. Each row has its kind, which is a space, `+` or `-`, and its text.
type Hunk<'d> = Vec<(char, &'d str)>;

/// Applies the added and removed rows of `diff`. A context row only finds its place, so a line that a fuzzy match gives
/// for it keeps its text.
pub(super) fn apply_unified_diff(
    current: &NormalizedText,
    diff: &str,
    allow_fuzzy: bool,
    threshold: f64,
) -> Result<AppliedDiff, WorkspaceError> {
    let diff = normalize_line_endings(diff.into());
    let mut lines = (1..=current.count_lines())
        .filter_map(|number| current.get_line(number))
        .collect::<Vec<_>>();
    let mut required = HashSet::new();
    let mut matches = Vec::new();
    for hunk in parse_hunks(&diff)? {
        let old = collect_rows(&hunk, '+');
        let start = find_position(&lines, &old, allow_fuzzy, threshold)?;
        required.extend(start + 1..=start + old.len());
        matches.push((start..start + old.len(), hunk));
    }
    matches.sort_by_key(|(range, _)| range.start);
    if matches
        .windows(2)
        .any(|pair| pair[0].0.end > pair[1].0.start)
    {
        return Err(WorkspaceError::Patch("patch hunks overlap".to_owned()));
    }

    let first_line = matches.first().map_or(1, |(range, _)| range.start + 1);
    let mut endings = LineEndings::new(current);
    for (range, hunk) in matches.into_iter().rev() {
        for (removed, added) in list_hunk_changes(&hunk, range.start).into_iter().rev() {
            endings.replace_lines(removed.start, &lines[removed.clone()], &added);
            lines.splice(removed, added);
        }
    }
    let mut source = lines.join("\n");
    if current.source.ends_with('\n') {
        source.push('\n');
    }
    let shown = LineRange {
        start: first_line.saturating_sub(2).max(1),
        end: first_line.saturating_add(4).min(lines.len()),
    };
    Ok(AppliedDiff {
        bytes: endings.serialize(&source),
        source,
        required,
        shown,
    })
}

/// Lists the old lines of each change in a hunk that begins at the zero-based line `start`, with the rows that replace
/// them.
fn list_hunk_changes<'d>(hunk: &Hunk<'d>, start: usize) -> Vec<(Range<usize>, Vec<&'d str>)> {
    let mut line = start;
    hunk.chunk_by(|(left, _), (right, _)| (*left == ' ') == (*right == ' '))
        .filter_map(|rows| {
            let first = line;
            line += rows.iter().filter(|(kind, _)| *kind != '+').count();
            (rows[0].0 != ' ').then(|| (first..line, collect_rows(rows, '-')))
        })
        .collect()
}

fn parse_hunks(diff: &str) -> Result<Vec<Hunk<'_>>, WorkspaceError> {
    let mut hunks: Vec<Hunk<'_>> = Vec::new();
    for line in diff.lines() {
        if line.starts_with("@@") {
            validate_last_hunk(&hunks)?;
            hunks.push(Vec::new());
            continue;
        }
        let hunk = hunks.last_mut().ok_or_else(|| {
            WorkspaceError::Patch("patch diff must begin with an @@ hunk header".to_owned())
        })?;
        let kind = line
            .chars()
            .next()
            .ok_or_else(|| WorkspaceError::Patch("patch hunk contains an empty row".to_owned()))?;
        if !matches!(kind, ' ' | '+' | '-') {
            return Err(WorkspaceError::Patch(
                "patch hunk rows must begin with space, '+', or '-'".to_owned(),
            ));
        }
        hunk.push((kind, &line[1..]));
    }
    validate_last_hunk(&hunks)?;
    if hunks.is_empty() {
        return Err(WorkspaceError::Patch(
            "patch diff must contain at least one hunk".to_owned(),
        ));
    }
    Ok(hunks)
}

fn validate_last_hunk(hunks: &[Hunk<'_>]) -> Result<(), WorkspaceError> {
    if hunks
        .last()
        .is_some_and(|hunk| hunk.iter().all(|(kind, _)| *kind == ' '))
    {
        return Err(WorkspaceError::Patch(
            "every patch hunk must contain a change".to_owned(),
        ));
    }
    Ok(())
}

fn collect_rows<'d>(hunk: &[(char, &'d str)], excluded: char) -> Vec<&'d str> {
    hunk.iter()
        .filter(|(kind, _)| *kind != excluded)
        .map(|(_, text)| *text)
        .collect()
}

/// Returns the zero-based index of the line where the old rows of a hunk begin.
fn find_position(
    lines: &[&str],
    old: &[&str],
    allow_fuzzy: bool,
    threshold: f64,
) -> Result<usize, WorkspaceError> {
    if !old.is_empty() {
        let mut positions = (0..lines.len()).filter(|start| lines[*start..].starts_with(old));
        match (positions.next(), positions.next()) {
            (Some(position), None) => return Ok(position),
            (Some(_), Some(_)) => {
                return Err(WorkspaceError::Patch(
                    "patch context is ambiguous".to_owned(),
                ));
            }
            (None, _) => (),
        }
    }
    if !allow_fuzzy {
        return Err(WorkspaceError::Patch(
            "patch context was not found".to_owned(),
        ));
    }

    let found = (!old.is_empty())
        .then(|| find_similar_window(lines, &old.join("\n"), threshold))
        .flatten();
    match found {
        Some(found) if found.is_unique => Ok(found.start),
        Some(_) => Err(WorkspaceError::Patch(
            "fuzzy patch context is ambiguous".to_owned(),
        )),
        None => Err(WorkspaceError::Patch(
            "fuzzy patch context was not found".to_owned(),
        )),
    }
}
