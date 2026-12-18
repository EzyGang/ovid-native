use std::collections::{BTreeSet, HashSet};

use ovid_native_core::{
    Authorization, LineRange, NormalizedText, ObservationReceipt, RenderedLine, Workspace,
    WorkspacePolicy,
};

use crate::workspace::WorkspaceError;
use crate::workspace::hashline_block::resolve_syntax_block;
use crate::workspace::hashline_types::HashlineOperation;
use crate::workspace::line_hash::compute_short_line_hash;
use crate::workspace::read_ranges::{ReadBudget, render_bounded};

pub(crate) struct AnchorScope<'a> {
    pub workspace: &'a Workspace,
    pub policy: &'a WorkspacePolicy,
    pub path: &'a str,
    pub text: &'a NormalizedText,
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
    let count = scope.text.count_lines();
    let rows = operations
        .iter()
        .flat_map(|operation| find_failed_lines(scope, operation))
        .flat_map(|line| line.saturating_sub(2).max(1)..=line.saturating_add(2).min(count))
        .collect::<BTreeSet<_>>();
    let ranges = rows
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
    let lines = render_bounded(scope.text, &ranges, budget);
    if lines.is_empty() {
        return error;
    }
    let Ok(receipt) = record_rows(scope, &lines) else {
        return error;
    };

    WorkspaceError::HashlineRejected {
        message: error.into_message(),
        path: scope.path.to_owned(),
        tag: receipt.tag,
        rows: lines,
    }
}

fn find_failed_lines(scope: &AnchorScope<'_>, operation: &HashlineOperation) -> Vec<usize> {
    let count = scope.text.count_lines();
    let anchor = match operation.kind.as_str() {
        "put_begin" => 1,
        "put_end" => count,
        _ => operation.start.unwrap_or(1),
    };
    let (start, end) = match operation.kind.as_str() {
        "put_block" | "cut_block" | "put_after_block" => {
            resolve_syntax_block(scope.path, &scope.text.source, anchor)
                .map_or((anchor, anchor), |(start, end)| (start.min(anchor), end))
        }
        _ => (anchor, operation.end.unwrap_or(anchor)),
    };

    (start..=end)
        .filter(|line| is_failed_line(scope, operation, *line))
        .collect()
}

fn is_failed_line(scope: &AnchorScope<'_>, operation: &HashlineOperation, line: usize) -> bool {
    let Some(source) = scope.text.get_line(line) else {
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
            .require_lines(scope.path, scope.text, &HashSet::from([line]))
            .is_err()
}

fn record_rows(
    scope: &AnchorScope<'_>,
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
