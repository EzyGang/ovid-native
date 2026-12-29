use std::collections::{HashMap, HashSet};

use crate::digest::compute_raw_sha256;
use crate::{NormalizedText, WorkspaceError};

/// The raw SHA-256 digest of each observed line, by its one-based number.
pub(crate) type LineDigests = HashMap<usize, [u8; 32]>;

/// An inclusive range of one-based line numbers.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct LineRange {
    /// The first line of the range.
    pub start: usize,
    /// The last line of the range.
    pub end: usize,
}

/// Formats a single-line range as `N` and a longer range as `A-B`.
impl std::fmt::Display for LineRange {
    fn fmt(&self, formatter: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        if self.start == self.end {
            write!(formatter, "{}", self.start)
        } else {
            write!(formatter, "{}-{}", self.start, self.end)
        }
    }
}

/// The lines that an edit changed, as one span in the old text and one span in the new text.
///
/// The lines before `start` and the lines after the span are identical in both texts. A span
/// with an end of `start - 1` is empty: the edit only inserted or only removed lines.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct EditSpan {
    /// The first changed line in the old text and in the new text.
    pub start: usize,
    /// The last changed line of the old text.
    pub old_end: usize,
    /// The last changed line of the new text.
    pub new_end: usize,
}

/// One line that a reader saw.
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct RenderedLine {
    /// The one-based line number.
    pub number: usize,
    /// The short line hash that the reader saw next to the line.
    pub short_hash: String,
    /// The line text without its line ending.
    pub text: String,
}

/// The ledger record of one observed file content.
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct ObservationReceipt {
    /// The normalized workspace-relative path.
    pub path: String,
    /// The first four characters of `content_sha256` in uppercase.
    pub tag: String,
    /// The [`compute_sha256`](crate::compute_sha256) digest of the normalized file text.
    pub content_sha256: String,
    /// The file generation at the time of the observation.
    pub generation: u64,
    /// The observed lines, as sorted ranges that do not touch.
    pub visible_ranges: Vec<LineRange>,
    /// The reader saw every line of the file.
    pub complete_presentation: bool,
}

/// The permission that the ledger gives for the current content of one file.
#[derive(Clone, Debug)]
pub struct Authorization {
    /// The receipt of the observed content.
    pub receipt: ObservationReceipt,
    line_digests: LineDigests,
}

impl Authorization {
    pub(crate) fn new(receipt: ObservationReceipt, line_digests: LineDigests) -> Self {
        Self {
            receipt,
            line_digests,
        }
    }

    /// Checks that the reader saw each of `lines` and that each line in `text` is unchanged.
    ///
    /// Returns [`WorkspaceError::UnseenLine`] for a line that the reader did not see, and
    /// [`WorkspaceError::ObservedLineChanged`] for a line that changed or no longer exists.
    pub fn require_lines(
        &self,
        path: &str,
        text: &NormalizedText,
        lines: &HashSet<usize>,
    ) -> Result<(), WorkspaceError> {
        for line in lines {
            let retained = self.line_digests.get(line).ok_or_else(|| {
                WorkspaceError::UnseenLine(format!(
                    "workspace line was not observed: {path}:{line}"
                ))
            })?;
            let current = text.get_line(*line).ok_or_else(|| {
                WorkspaceError::ObservedLineChanged(format!(
                    "observed workspace line no longer exists: {path}:{line}"
                ))
            })?;
            if *retained != compute_raw_sha256(current.as_bytes()) {
                return Err(WorkspaceError::ObservedLineChanged(format!(
                    "observed workspace line changed: {path}:{line}"
                )));
            }
        }

        Ok(())
    }

    /// Checks that the reader saw every line of the file.
    ///
    /// Returns [`WorkspaceError::UnseenLine`] when the observation is not complete.
    pub fn require_complete(&self, path: &str) -> Result<(), WorkspaceError> {
        if !self.receipt.complete_presentation {
            return Err(WorkspaceError::UnseenLine(format!(
                "complete workspace file observation is required: {path}"
            )));
        }

        Ok(())
    }

    pub(crate) fn carry_lines(&self, text: &NormalizedText, span: EditSpan) -> LineDigests {
        self.line_digests
            .iter()
            .filter_map(|(&line, &digest)| {
                let moved = if line < span.start {
                    line
                } else if line > span.old_end {
                    (line - span.old_end).checked_add(span.new_end)?
                } else {
                    return None;
                };
                // A tag can name older content, so each carried line must still match.
                let current = text.get_line(moved)?;
                (compute_raw_sha256(current.as_bytes()) == digest).then_some((moved, digest))
            })
            .collect()
    }
}

pub(crate) fn build_line_ranges(lines: impl Iterator<Item = usize>) -> Vec<LineRange> {
    let mut lines = lines.collect::<Vec<_>>();
    lines.sort_unstable();
    let mut ranges: Vec<LineRange> = Vec::new();
    for line in lines {
        match ranges.last_mut() {
            Some(range) if line <= range.end.saturating_add(1) => range.end = line,
            _ => ranges.push(LineRange {
                start: line,
                end: line,
            }),
        }
    }
    ranges
}
