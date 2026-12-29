use std::ops::{Range, RangeInclusive};

use crate::files::hashline::block::resolve_syntax_block;
use crate::files::hashline::rejection::{AnchorScope, reject_anchors, reject_hashless_anchors};
use crate::files::hashline::types::{EditAction, HashlineOperation, ResolvedEdit};
use crate::workspace::WorkspaceError;
use crate::workspace::line_hash::format_line_hash;

/// Finds the lines of each statement and checks that the agent saw their current content.
///
/// All statements with an unseen or changed anchor give one rejection with the current rows.
pub(crate) fn resolve_operations(
    scope: &AnchorScope<'_>,
    operations: &[&HashlineOperation],
) -> Result<Vec<ResolvedEdit>, WorkspaceError> {
    if let Some(error) = reject_hashless_anchors(scope, operations) {
        return Err(error);
    }
    let mut resolved = Vec::new();
    let mut placed: Vec<(Range<usize>, &HashlineOperation)> = Vec::new();
    let mut rejected = Vec::new();
    let mut rejection = None;
    for &operation in operations {
        let edit = match scope.resolve_edit(operation) {
            Err(
                error @ (WorkspaceError::UnseenLine(_) | WorkspaceError::ObservedLineChanged(_)),
            ) => {
                rejection.get_or_insert(error);
                rejected.push(operation);
                continue;
            }
            other => other?,
        };
        // An insertion has an empty range, so it overlaps only with a range that has lines on both of its sides.
        let overlap = placed
            .iter()
            .find(|(other, _)| edit.lines.start < other.end && other.start < edit.lines.end);
        if let Some(other) = overlap {
            let current = (edit.lines, operation);
            return Err(build_overlap_error(scope.rows.path, other, &current));
        }
        placed.push((edit.lines.clone(), operation));
        resolved.push(edit);
    }

    rejection.map_or(Ok(resolved), |error| {
        Err(reject_anchors(scope, error, &rejected))
    })
}

impl AnchorScope<'_> {
    pub(crate) fn validate_hash(
        &self,
        line: usize,
        expected: Option<&str>,
    ) -> Result<(), WorkspaceError> {
        let path = self.rows.path;
        let source = self.rows.text.get_line(line).ok_or_else(|| {
            WorkspaceError::ObservedLineChanged(format!(
                "Hashline anchor no longer exists; reread {path}:{line}"
            ))
        })?;
        if expected.is_some_and(|hash| !hash.eq_ignore_ascii_case(&format_line_hash(source))) {
            return Err(WorkspaceError::ObservedLineChanged(format!(
                "Hashline anchor hash changed; reread {path}:{line}"
            )));
        }
        Ok(())
    }

    pub(crate) fn require_lines(&self, lines: RangeInclusive<usize>) -> Result<(), WorkspaceError> {
        Ok(self
            .authorization
            .require_lines(self.rows.path, self.rows.text, &lines.collect())?)
    }

    fn resolve_edit(&self, operation: &HashlineOperation) -> Result<ResolvedEdit, WorkspaceError> {
        let lines = match operation.kind.as_str() {
            "put_range" | "cut_range" => self.resolve_range(operation)?,
            "put_block" | "cut_block" => self.resolve_block(operation)?,
            "put_after_block" => {
                let end = self.resolve_block(operation)?.end;
                end..end
            }
            "put_before" => {
                let gap = self.resolve_anchor(operation)? - 1;
                gap..gap
            }
            "put_after" => {
                let gap = self.resolve_anchor(operation)?;
                gap..gap
            }
            "put_begin" => {
                self.require_boundary(1)?;
                0..0
            }
            "put_end" => {
                let gap = self.rows.text.count_lines();
                self.require_boundary(gap)?;
                gap..gap
            }
            kind => {
                return Err(WorkspaceError::Patch(format!(
                    "unsupported Hashline operation: {kind}"
                )));
            }
        };
        let action = match &operation.register {
            register if operation.kind.starts_with("cut") => EditAction::Cut(register.clone()),
            None if !operation.body.is_empty() => EditAction::Write(operation.body.clone()),
            register => EditAction::Paste(register.clone()),
        };
        Ok(ResolvedEdit { lines, action })
    }

    fn resolve_range(&self, operation: &HashlineOperation) -> Result<Range<usize>, WorkspaceError> {
        let start = self.require_line_number(operation.start)?;
        let end = self.require_line_number(operation.end)?;
        if start > end {
            return Err(WorkspaceError::Patch(format!(
                "Hashline range is reversed: {}:{start}-{end}",
                self.rows.path
            )));
        }
        self.validate_hash(start, operation.start_hash.as_deref())?;
        self.validate_hash(end, operation.end_hash.as_deref())?;
        self.require_lines(start..=end)?;
        Ok(start - 1..end)
    }

    fn resolve_block(&self, operation: &HashlineOperation) -> Result<Range<usize>, WorkspaceError> {
        let anchor = self.resolve_anchor(operation)?;
        let (start, end) = resolve_syntax_block(self.rows.path, &self.rows.text.source, anchor)?;
        self.require_lines(start..=end)?;
        Ok(start - 1..end)
    }

    fn resolve_anchor(&self, operation: &HashlineOperation) -> Result<usize, WorkspaceError> {
        let line = self.require_line_number(operation.start)?;
        self.validate_hash(line, operation.start_hash.as_deref())?;
        self.require_lines(line..=line)?;
        Ok(line)
    }

    /// An insertion at an end of the file needs the line at this end. An empty file has no line.
    fn require_boundary(&self, line: usize) -> Result<(), WorkspaceError> {
        if self.rows.text.count_lines() == 0 {
            return Ok(self.authorization.require_complete(self.rows.path)?);
        }
        self.require_lines(line..=line)
    }

    fn require_line_number(&self, value: Option<usize>) -> Result<usize, WorkspaceError> {
        value.filter(|line| *line > 0).ok_or_else(|| {
            WorkspaceError::Patch(format!(
                "Hashline locator is missing a line number: {}",
                self.rows.path
            ))
        })
    }
}

fn build_overlap_error(
    path: &str,
    first: &(Range<usize>, &HashlineOperation),
    second: &(Range<usize>, &HashlineOperation),
) -> WorkspaceError {
    let format_anchor = |line: Option<usize>, hash: &Option<String>| {
        let hash = hash.as_deref().unwrap_or_default();
        format!("{}:{hash}", line.unwrap_or_default())
    };
    let describe = |(lines, operation): &(Range<usize>, &HashlineOperation)| {
        let statement = operation.format_statement(
            &format_anchor(operation.start, &operation.start_hash),
            &format_anchor(operation.end, &operation.end_hash),
        );
        match lines.is_empty() {
            true => format!("{statement} inserts after line {}", lines.end),
            false => format!("{statement} covers lines {}-{}", lines.start + 1, lines.end),
        }
    };
    WorkspaceError::Patch(format!(
        "Hashline statements overlap in {path}: {}, and {}. A line can change in one statement \
         only. Merge the two statements into one, or drop one of them. A PUT range already deletes \
         the lines that it replaces.",
        describe(first),
        describe(second),
    ))
}
