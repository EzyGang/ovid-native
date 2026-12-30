use std::collections::HashSet;
use std::ops::Range;

use ovid_native_core::{LineRange, NormalizedText, Workspace, compute_sha256};

use crate::files::line_endings::LineEndings;
use crate::files::text_similarity::find_similar_window;
use crate::files::{EditPolicy, MutationContext};
use crate::workspace::change::{LandedChange, build_edit_result, record_change};
use crate::workspace::workflows::{carry_observation, load_current};
use crate::workspace::{EditResult, WorkspaceError, compute_file_diff, replace_path_atomically};

pub(crate) fn replace_text(
    workspace: &Workspace,
    path: &str,
    old_string: &str,
    new_string: &str,
    replace_all: bool,
    context: &MutationContext,
) -> Result<EditResult, WorkspaceError> {
    if old_string.is_empty() {
        return Err(WorkspaceError::Patch(
            "replace old string must be non-empty".to_owned(),
        ));
    }
    let path = workspace.normalize_path(path)?;
    let _coordinator = workspace.acquire_write_guard()?;
    context.validate_mode("replace")?;

    let (target, current) = load_current(workspace, &path, &context.policy)?;
    let before = compute_sha256(current.source.as_bytes());
    let authorization = workspace
        .lock_observations()?
        .authorize_current(&path, &before)?;
    let old = NormalizedText::from_replacement(old_string).source;
    let new = NormalizedText::from_replacement(new_string).source;
    let exact = current
        .source
        .match_indices(&old)
        .map(|(start, _)| start..start + old.len())
        .collect::<Vec<_>>();
    let (matches, strategy, confidence) = if exact.is_empty() {
        let (range, confidence) = find_fuzzy_match(&current, &old, &context.edit_policy)?
            .ok_or_else(|| WorkspaceError::Patch(format!("replace text was not found: {path}")))?;
        (vec![range], "fuzzy", confidence)
    } else {
        (exact, "exact", 1.0)
    };
    if !replace_all && matches.len() > 1 {
        return Err(WorkspaceError::Patch(format!(
            "replace text is ambiguous: {path}"
        )));
    }

    let required = matches
        .iter()
        .flat_map(|range| {
            current.find_line_number(range.start)..=current.find_line_number(range.end - 1)
        })
        .collect::<HashSet<_>>();
    authorization.require_lines(&path, &current, &required)?;
    let text =
        NormalizedText::from_replacement(&apply_replacements(&current.source, &matches, &new));
    let mut endings = LineEndings::new(&current);
    for range in matches.iter().rev() {
        let first_line = current.find_line_number(range.start) - 1;
        endings.replace_text(first_line, &current.source[range.clone()], &new);
    }
    let bytes = endings.serialize(&text.source);
    context.ensure_active()?;
    replace_path_atomically(&target, &path, &before, &bytes)?;

    let landed = LandedChange {
        path,
        operation: "update",
        destination: None,
        before_sha256: Some(before),
        shown: find_shown_lines(&current, &matches, &new, text.count_lines()),
        carried: carry_observation(authorization, &current.source, &text.source),
        diff: Some(compute_file_diff(&current.source, &text.source)),
        text: Some(text),
    };
    let (change, post) = record_change(workspace, &context.policy, landed)?;
    Ok(EditResult {
        matching_strategy: Some(strategy),
        confidence: Some(confidence),
        ..build_edit_result(context, vec![change], post.into_iter().collect())
    })
}

fn apply_replacements(source: &str, matches: &[Range<usize>], replacement: &str) -> String {
    let capacity = source
        .len()
        .saturating_add(replacement.len().saturating_mul(matches.len()));
    let mut result = String::with_capacity(capacity);
    let mut cursor = 0;
    for range in matches {
        result.push_str(&source[cursor..range.start]);
        result.push_str(replacement);
        cursor = range.end;
    }
    result.push_str(&source[cursor..]);
    result
}

/// Returns the lines from two lines before the first match to two lines after the last match.
fn find_shown_lines(
    current: &NormalizedText,
    matches: &[Range<usize>],
    replacement: &str,
    total_lines: usize,
) -> Option<LineRange> {
    let (first, last) = matches.first().zip(matches.last())?;
    let start = current.find_line_number(first.start);
    let replaced_text = &current.source[first.start..last.end];
    let changed_breaks = replacement
        .matches('\n')
        .count()
        .max(replaced_text.matches('\n').count());
    Some(LineRange {
        start: start.saturating_sub(2).max(1),
        end: (start + changed_breaks + 3).min(total_lines),
    })
}

fn find_fuzzy_match(
    current: &NormalizedText,
    old: &str,
    policy: &EditPolicy,
) -> Result<Option<(Range<usize>, f64)>, WorkspaceError> {
    if !policy.allow_fuzzy_replace {
        return Ok(None);
    }
    let lines = (1..=current.count_lines())
        .filter_map(|number| current.get_line(number))
        .collect::<Vec<_>>();
    // A last line break ends the last line of the old text. It does not start one more line.
    let old_lines = old.strip_suffix('\n').unwrap_or(old);
    let Some(found) = find_similar_window(&lines, old_lines, policy.fuzzy_replace_threshold) else {
        return Ok(None);
    };
    if !found.is_unique {
        return Err(WorkspaceError::Patch(
            "fuzzy replace candidate is ambiguous".to_owned(),
        ));
    }
    let first = current.get_line_bounds(found.start + 1);
    let last = current.get_line_bounds(found.start + old_lines.split('\n').count());
    let line_break = old.len() - old_lines.len();
    Ok(first.zip(last).map(|(first, last)| {
        let end = (last.end + line_break).min(current.source.len());
        (first.start..end, found.similarity)
    }))
}
