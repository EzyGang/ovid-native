use std::ops::Range;

use ovid_native_core::{LineEnding, NormalizedText};

use crate::workspace::list_replaced_rows;

/// The line ending of each line of a file, while an edit changes its lines.
///
/// The list is empty for a file whose line endings are all the same, because each new line then gets that line ending.
pub(super) struct LineEndings<'t> {
    current: &'t NormalizedText,
    endings: Vec<LineEnding>,
}

impl<'t> LineEndings<'t> {
    pub(super) fn new(current: &'t NormalizedText) -> Self {
        Self {
            current,
            endings: current.mixed_line_endings().to_vec(),
        }
    }

    /// Puts the lines `new` in the place of the lines `old`, which begin at the zero-based line `start`.
    ///
    /// A line that is in both keeps its line ending. A new line gets the line ending of the line that it replaces, or
    /// of its neighbor.
    pub(super) fn replace_lines(&mut self, start: usize, old: &[&str], new: &[&str]) {
        if self.endings.is_empty() {
            return;
        }

        let prefix = old
            .iter()
            .zip(new)
            .take_while(|(left, right)| left == right);
        let prefix = prefix.count();
        let (old, new) = (&old[prefix..], &new[prefix..]);
        let suffix = old.iter().rev().zip(new.iter().rev());
        let suffix = suffix.take_while(|(left, right)| left == right).count();
        let (old, new) = (&old[..old.len() - suffix], &new[..new.len() - suffix]);
        for (removed, added) in list_replaced_rows(old, new).into_iter().rev() {
            let start = start + prefix + removed.start;
            self.replace_range(start..start + removed.len(), added.len());
        }
    }

    /// Puts the text `new` in the place of the text `old`, which begins in the zero-based line `start`.
    ///
    /// The text after the last line break stays in the line that continues after it.
    pub(super) fn replace_text(&mut self, start: usize, old: &str, new: &str) {
        let [old, new] = [old, new].map(|text| {
            let mut lines = text.split('\n').collect::<Vec<_>>();
            lines.pop();
            lines
        });
        self.replace_lines(start, &old, &new);
    }

    /// Returns the disk bytes of `source`, the text after all replacements.
    pub(super) fn serialize(&self, source: &str) -> Vec<u8> {
        self.current
            .serialize_with_line_endings(source, &self.endings)
    }

    fn replace_range(&mut self, lines: Range<usize>, count: usize) {
        let Some(last) = self.endings.last().copied() else {
            return;
        };
        let last_replaced = lines.end.saturating_sub(1).max(lines.start);
        let added = (lines.start..lines.start + count)
            .map(|line| {
                let place = line.min(last_replaced);
                self.endings.get(place).copied().unwrap_or(last)
            })
            .collect::<Vec<_>>();
        // The last line can have no line ending in the list.
        let length = self.endings.len();
        self.endings
            .splice(lines.start.min(length)..lines.end.min(length), added);
    }
}
