use std::ops::Range;

use crate::python_boundary::native_tuples;

/// A one-based line, a one-based column in characters, and a zero-based byte offset.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub(crate) struct SourcePosition {
    pub line: usize,
    pub column: usize,
    pub byte_offset: usize,
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub(crate) struct SourceRange {
    pub start: SourcePosition,
    pub end: SourcePosition,
}

native_tuples! {
    SourcePosition { line, column, byte_offset }
    SourceRange { start, end }
}

/// The start of each line of a text, so that a position needs no scan from the first byte.
pub(crate) struct LineIndex<'s> {
    source: &'s str,
    starts: Vec<usize>,
}

impl<'s> LineIndex<'s> {
    pub(crate) fn new(source: &'s str) -> Self {
        let mut starts = vec![0];
        starts.extend(source.match_indices('\n').map(|(index, _)| index + 1));
        Self { source, starts }
    }

    /// Returns the one-based line `number` with its line ending. The text after a final line
    /// ending is one more line, which is empty.
    pub(crate) fn get_line(&self, number: usize) -> Option<&'s str> {
        let start = *self.starts.get(number.checked_sub(1)?)?;
        let end = self.starts.get(number).copied();
        Some(&self.source[start..end.unwrap_or(self.source.len())])
    }

    /// Returns the one-based number of the line that holds the byte `offset`.
    pub(crate) fn find_line_number(&self, offset: usize) -> usize {
        self.starts.partition_point(|start| *start <= offset)
    }

    pub(crate) fn locate(&self, range: Range<usize>) -> SourceRange {
        SourceRange {
            start: self.locate_offset(range.start),
            end: self.locate_offset(range.end),
        }
    }

    fn locate_offset(&self, byte_offset: usize) -> SourcePosition {
        let line = self.find_line_number(byte_offset);
        let before = &self.source[self.starts[line - 1]..byte_offset];
        SourcePosition {
            line,
            column: before.chars().count() + 1,
            byte_offset,
        }
    }
}
