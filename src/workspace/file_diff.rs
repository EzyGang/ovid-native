use std::ops::Range;

use crate::workspace::workflows::find_edit_span;

/// The counts include the rows that a limit keeps out of `rows`.
#[derive(Clone, Debug, Default, Eq, PartialEq)]
pub(crate) struct FileDiff {
    pub removed: usize,
    pub added: usize,
    pub rows: Vec<DiffRow>,
}

/// `line` counts in the old text for a removed row, and in the new text for an added row.
#[derive(Clone, Debug, Eq, PartialEq)]
pub(crate) struct DiffRow {
    pub kind: DiffRowKind,
    pub line: usize,
    pub text: String,
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub(crate) enum DiffRowKind {
    Removed,
    Added,
}

/// Returns at most 200 changed rows with at most 16 KiB of text, because the result stays in the session.
pub(crate) fn compute_file_diff(before: &str, after: &str) -> FileDiff {
    let mut diff = FileDiff::default();
    let Some(span) = find_edit_span(before, after) else {
        return diff;
    };
    let kept = span.start - 1;
    let old: Vec<_> = before.lines().take(span.old_end).skip(kept).collect();
    let new: Vec<_> = after.lines().take(span.new_end).skip(kept).collect();
    let mut free_bytes = Some(16_384_usize);
    for (kind, index) in list_changes(&old, &new) {
        let text = match kind {
            DiffRowKind::Removed => {
                diff.removed += 1;
                old[index]
            }
            DiffRowKind::Added => {
                diff.added += 1;
                new[index]
            }
        };
        // The first row above a limit ends the list, so the rows have no hidden gap.
        free_bytes = free_bytes
            .filter(|_| diff.rows.len() < 200)
            .and_then(|free| free.checked_sub(text.len()));
        if free_bytes.is_some() {
            diff.rows.push(DiffRow {
                kind,
                line: kept + index + 1,
                text: text.to_owned(),
            });
        }
    }
    diff
}

/// Lists the changed rows from top to bottom. The removed rows of one place come before its added rows.
fn list_changes(old: &[&str], new: &[&str]) -> Vec<(DiffRowKind, usize)> {
    let mut changes = Vec::new();
    for (removed, added) in list_replaced_rows(old, new) {
        changes.extend(removed.map(|index| (DiffRowKind::Removed, index)));
        changes.extend(added.map(|index| (DiffRowKind::Added, index)));
    }
    changes
}

/// Lists each range of old rows with the range of new rows that takes its place, from top to bottom.
pub(crate) fn list_replaced_rows(old: &[&str], new: &[&str]) -> Vec<(Range<usize>, Range<usize>)> {
    let mut replaced = Vec::new();
    let (mut next_old, mut next_new) = (0, 0);
    let end = (old.len(), new.len());
    for (kept_old, kept_new) in find_kept_rows(old, new).into_iter().chain([end]) {
        if (next_old, next_new) != (kept_old, kept_new) {
            replaced.push((next_old..kept_old, next_new..kept_new));
        }
        (next_old, next_new) = (kept_old + 1, kept_new + 1);
    }
    replaced
}

/// Pairs the rows that both texts keep, with the greedy algorithm of Myers ("An O(ND) Difference Algorithm").
///
/// The cost grows with the square of the changed rows, so texts with more than 1,000 changed rows keep no row.
fn find_kept_rows(old: &[&str], new: &[&str]) -> Vec<(usize, usize)> {
    let limit = (old.len() + new.len()).min(1_000);
    // Diagonal `center` holds the pairs with equal indices, so each index below stays positive.
    let center = limit + 1;
    let mut ends = vec![0_usize; 2 * limit + 3];
    let mut history = Vec::new();
    for depth in 0..=limit {
        let first = center - depth - 1;
        history.push(ends[first..=center + depth + 1].to_vec());
        for diagonal in (first + 1..=center + depth).step_by(2) {
            let (_, mut row) = find_origin(&history[depth], diagonal - first);
            while row < old.len()
                && row + center - diagonal < new.len()
                && old[row] == new[row + center - diagonal]
            {
                row += 1;
            }
            ends[diagonal] = row;
            if row >= old.len() && row + center - diagonal >= new.len() {
                return trace_kept_rows(&history, old.len(), diagonal, center);
            }
        }
    }
    Vec::new()
}

/// Returns the place in `ends` that the path to `place` comes from, and the first old row of the path after that step.
fn find_origin(ends: &[usize], place: usize) -> (usize, usize) {
    let is_first = place == 1;
    let is_last = place + 2 == ends.len();
    match is_first || (!is_last && ends[place - 1] < ends[place + 1]) {
        true => (place + 1, ends[place + 1]),
        false => (place - 1, ends[place - 1] + 1),
    }
}

fn trace_kept_rows(
    history: &[Vec<usize>],
    mut row: usize,
    mut diagonal: usize,
    center: usize,
) -> Vec<(usize, usize)> {
    let mut kept = Vec::new();
    for (depth, ends) in history.iter().enumerate().rev() {
        let first = center - depth - 1;
        let (origin, start) = find_origin(ends, diagonal - first);
        kept.extend((start..row).rev().map(|row| (row, row + center - diagonal)));
        row = ends[origin];
        diagonal = origin + first;
    }
    kept.reverse();
    kept
}
