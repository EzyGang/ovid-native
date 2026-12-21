use std::collections::{BTreeSet, HashSet};
use std::ops::RangeInclusive;

use ovid_native_core::{
    Authorization, LineRange, NormalizedText, ObservationReceipt, RenderedLine, Workspace,
    WorkspacePolicy, compute_sha256,
};

use crate::workspace::WorkspaceError;
use crate::workspace::hashline_block::resolve_syntax_block;
use crate::workspace::hashline_types::HashlineOperation;
use crate::workspace::line_hash::compute_short_line_hash;
use crate::workspace::read_ranges::{ReadBudget, render_bounded};

#[derive(Clone, Copy)]
pub(crate) struct RowScope<'a> {
    pub workspace: &'a Workspace,
    pub policy: &'a WorkspacePolicy,
    pub path: &'a str,
    pub text: &'a NormalizedText,
}

pub(crate) struct AnchorScope<'a> {
    pub rows: RowScope<'a>,
    pub authorization: &'a Authorization,
}

/// Turns the first anchor failure of a section into a rejection that shows the current rows.
///
/// The rows run from two lines before to two lines after each failed line, with at most 80
/// rows. The ledger records the rows, so their tag authorizes a new edit without a read. The
/// original error stays when no row exists or the ledger cannot record the rows.
pub(crate) fn reject_anchors(
    scope: &AnchorScope<'_>,
    error: WorkspaceError,
    operations: &[&HashlineOperation],
) -> WorkspaceError {
    let lines = operations
        .iter()
        .flat_map(|operation| {
            find_target_lines(&scope.rows, operation)
                .filter(move |line| is_failed_line(scope, operation, *line))
        })
        .collect::<Vec<_>>();
    show_current_rows(&scope.rows, error, &lines)
}

/// Turns a section tag that the ledger cannot resolve into a rejection that shows the current rows.
///
/// Each line that an operation targets counts as failed. The rows follow the rules of
/// [`reject_anchors`].
pub(crate) fn reject_unknown_tag(
    scope: &RowScope<'_>,
    error: WorkspaceError,
    operations: &[HashlineOperation],
) -> WorkspaceError {
    let lines = operations
        .iter()
        .flat_map(|operation| find_target_lines(scope, operation))
        .collect::<Vec<_>>();
    show_current_rows(scope, error, &lines)
}

/// Rejects a section without statements and shows the first current rows with their tag.
///
/// The original error stays when the file has no rows or the ledger cannot record the rows.
pub(crate) fn reject_empty_section(scope: &RowScope<'_>) -> WorkspaceError {
    let error = WorkspaceError::Patch(format!(
        "Hashline section of {} has no statements. A section needs at least one statement.",
        scope.path
    ));
    show_current_rows(scope, error, &[1])
}

/// Rejects anchors without a line hash when the section tag does not name the current content.
///
/// The tag of the current content proves that each observed line is unchanged, so its anchors
/// need no hash. For another tag, the message gives each hashless statement with the current
/// hashes, and the rows follow the rules of [`reject_anchors`]. Returns `None` otherwise.
pub(crate) fn reject_hashless_anchors(
    scope: &AnchorScope<'_>,
    operations: &[HashlineOperation],
) -> Option<WorkspaceError> {
    let (path, text) = (scope.rows.path, scope.rows.text);
    let (lines, corrections): (Vec<_>, Vec<_>) = operations
        .iter()
        .filter_map(|operation| format_hash_correction(text, operation))
        .unzip();
    let receipt = &scope.authorization.receipt;
    if corrections.is_empty() || receipt.content_sha256 == compute_sha256(text.source.as_bytes()) {
        return None;
    }

    let error = WorkspaceError::Patch(format!(
        "Each anchor needs its line hash, because {path}#{} does not name the current content of \
         {path}.\n{}",
        receipt.tag,
        corrections.join("\n")
    ));
    Some(show_current_rows(&scope.rows, error, &lines.concat()))
}

fn find_target_lines(scope: &RowScope<'_>, operation: &HashlineOperation) -> RangeInclusive<usize> {
    let anchor = match operation.kind.as_str() {
        "put_begin" => 1,
        "put_end" => scope.text.count_lines(),
        _ => operation.start.unwrap_or(1),
    };
    let (start, end) = match operation.kind.as_str() {
        "put_block" | "cut_block" | "put_after_block" => {
            resolve_syntax_block(scope.path, &scope.text.source, anchor)
                .map_or((anchor, anchor), |(start, end)| (start.min(anchor), end))
        }
        _ => (anchor, operation.end.unwrap_or(anchor)),
    };

    start..=end
}

fn is_failed_line(scope: &AnchorScope<'_>, operation: &HashlineOperation, line: usize) -> bool {
    let Some(source) = scope.rows.text.get_line(line) else {
        return true;
    };
    let actual = format!("{:02X}", compute_short_line_hash(source.as_bytes()));
    let hash_changed = [
        (operation.start, operation.start_hash.as_deref()),
        (operation.end, operation.end_hash.as_deref()),
    ]
    .into_iter()
    .any(|(anchor, expected)| {
        anchor == Some(line) && expected.is_some_and(|value| !value.eq_ignore_ascii_case(&actual))
    });

    hash_changed
        || scope
            .authorization
            .require_lines(scope.rows.path, scope.rows.text, &HashSet::from([line]))
            .is_err()
}

fn show_current_rows(
    scope: &RowScope<'_>,
    error: WorkspaceError,
    lines: &[usize],
) -> WorkspaceError {
    let count = scope.text.count_lines();
    let ranges = lines
        .iter()
        .flat_map(|line| line.saturating_sub(2).max(1)..=line.saturating_add(2).min(count))
        .collect::<BTreeSet<_>>()
        .into_iter()
        .take(80)
        .map(|line| LineRange {
            start: line,
            end: line,
        })
        .collect::<Vec<_>>();
    let budget = ReadBudget {
        bytes: scope.policy.max_read_bytes,
        rendered: u64::MAX,
    };
    let rows = render_bounded(scope.text, &ranges, budget);
    if rows.is_empty() {
        return error;
    }
    let Ok(receipt) = record_rows(scope, &rows) else {
        return error;
    };

    WorkspaceError::HashlineRejected {
        message: error.into_message(),
        path: scope.path.to_owned(),
        tag: receipt.tag,
        rows,
    }
}

fn record_rows(
    scope: &RowScope<'_>,
    lines: &[RenderedLine],
) -> Result<ObservationReceipt, WorkspaceError> {
    let generation = scope.workspace.get_file_generation(scope.path)?;
    Ok(scope.workspace.lock_observations()?.record(
        scope.path,
        scope.text,
        generation,
        lines,
        lines.len() == scope.text.count_lines(),
        (
            scope.policy.max_observation_entries,
            scope.policy.max_observation_store_bytes,
        ),
    )?)
}

fn format_hash_correction(
    text: &NormalizedText,
    operation: &HashlineOperation,
) -> Option<(Vec<usize>, String)> {
    let mut missing = [
        (operation.start, &operation.start_hash),
        (operation.end, &operation.end_hash),
    ]
    .into_iter()
    .filter_map(|(line, hash)| line.filter(|_| hash.is_none()))
    .collect::<Vec<_>>();
    missing.dedup();
    let subject = match missing.as_slice() {
        [] => return None,
        [line] => format!("Line {line} needs its hash"),
        [start, .., end] => format!("Lines {start} and {end} need their hashes"),
    };
    let anchor = |line: usize| {
        let hash = compute_short_line_hash(text.get_line(line)?.as_bytes());
        Some(format!("{line}:{hash:02X}"))
    };
    let start = anchor(operation.start?)?;
    let locator = match operation.kind.as_str() {
        "put_range" | "cut_range" if operation.end != operation.start => {
            format!("{start}.={}", anchor(operation.end?)?)
        }
        "put_block" | "cut_block" => format!("{start}*"),
        "put_before" => format!("<{start}"),
        "put_after" => format!(">{start}"),
        "put_after_block" => format!(">{start}*"),
        _ => start,
    };
    let suffix = match &operation.register {
        Some(register) => format!(" @{register}"),
        None if operation.body.is_empty() => String::new(),
        None => ":".to_owned(),
    };
    let statement = format!(
        "{} {locator}{suffix}",
        operation.kind.get(..3)?.to_ascii_uppercase()
    );
    Some((missing, format!("{subject}: write {statement}.")))
}
