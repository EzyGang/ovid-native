use std::borrow::Cow;
use std::ops::Range;

use crate::WorkspaceError;

/// The line ending that a file uses on disk.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum LineEnding {
    /// `\n`
    Lf,
    /// `\r\n`
    CrLf,
    /// `\r`
    Cr,
}

/// The byte order mark and the line ending that restore the disk bytes of a text.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct TextSerialization {
    /// The file starts with a UTF-8 byte order mark.
    pub bom: bool,
    /// The line ending of the file. A file that contains `\r\n` uses [`LineEnding::CrLf`].
    pub line_ending: LineEnding,
}

/// UTF-8 text with `\n` line endings and its one-based line index.
///
/// The text keeps the [`TextSerialization`] of its source, so that a changed text can go back to
/// the disk with the same byte order mark and line ending.
#[derive(Clone, Debug)]
pub struct NormalizedText {
    /// The text without a byte order mark and with `\n` line endings.
    pub source: String,
    /// The disk form of the text.
    pub serialization: TextSerialization,
    line_bounds: Vec<Range<usize>>,
}

impl NormalizedText {
    /// Decodes the bytes of a file.
    ///
    /// Returns [`WorkspaceError::Binary`] for a NUL byte and [`WorkspaceError::Encoding`] for
    /// bytes that are not UTF-8.
    pub fn decode(bytes: Vec<u8>) -> Result<Self, WorkspaceError> {
        if bytes.contains(&0) {
            return Err(WorkspaceError::Binary(
                "workspace file contains binary content. Read it with a command or a tool that converts it to text".to_owned(),
            ));
        }

        let mut source = String::from_utf8(bytes).map_err(|_| {
            WorkspaceError::Encoding("workspace file is not valid UTF-8".to_owned())
        })?;
        let bom = source.starts_with(BYTE_ORDER_MARK);
        if bom {
            source.drain(..BYTE_ORDER_MARK.len_utf8());
        }

        Ok(Self::build(source, bom))
    }

    /// Normalizes a replacement text that a caller supplies.
    ///
    /// A leading `U+FEFF` character sets the byte order mark.
    #[must_use]
    pub fn from_replacement(source: &str) -> Self {
        match source.strip_prefix(BYTE_ORDER_MARK) {
            Some(without_bom) => Self::build(without_bom.to_owned(), true),
            None => Self::build(source.to_owned(), false),
        }
    }

    /// Returns the number of lines. A final `\n` does not start a new line.
    #[must_use]
    pub fn count_lines(&self) -> usize {
        self.line_bounds.len()
    }

    /// Returns the one-based line `number` without its line ending.
    #[must_use]
    pub fn get_line(&self, number: usize) -> Option<&str> {
        number
            .checked_sub(1)
            .and_then(|index| self.line_bounds.get(index))
            .map(|bounds| &self.source[bounds.clone()])
    }

    /// Returns the byte range of the one-based line `number` in [`NormalizedText::source`].
    #[must_use]
    pub fn get_line_bounds(&self, number: usize) -> Option<Range<usize>> {
        number
            .checked_sub(1)
            .and_then(|index| self.line_bounds.get(index))
            .cloned()
    }

    /// Returns the one-based number of the line that holds the byte `offset` of
    /// [`NormalizedText::source`]. A line ending belongs to the line that it ends.
    #[must_use]
    pub fn find_line_number(&self, offset: usize) -> usize {
        self.line_bounds
            .partition_point(|bounds| bounds.start <= offset)
            .max(1)
    }

    /// Returns the byte range of the one-based line `number` in [`NormalizedText::serialize`].
    #[must_use]
    pub fn get_serialized_line_bounds(&self, number: usize) -> Option<Range<usize>> {
        let mut bounds = self.get_line_bounds(number)?;
        let bom_bytes = usize::from(self.serialization.bom) * 3;
        let line_ending_bytes = match self.serialization.line_ending {
            LineEnding::CrLf => number.checked_sub(1)?,
            LineEnding::Lf | LineEnding::Cr => 0,
        };
        let offset = bom_bytes.saturating_add(line_ending_bytes);
        bounds.start = bounds.start.saturating_add(offset);
        bounds.end = bounds.end.saturating_add(offset);
        Some(bounds)
    }

    /// Returns the disk bytes of the text.
    #[must_use]
    pub fn serialize(&self) -> Vec<u8> {
        serialize_source(&self.source, &self.serialization)
    }

    /// Returns the disk bytes of `source` with the serialization of this text.
    #[must_use]
    pub fn serialize_with_current(&self, source: &str) -> Vec<u8> {
        serialize_source(source, &self.serialization)
    }

    fn build(source: String, bom: bool) -> Self {
        let line_ending = detect_line_ending(&source);
        let source = normalize_line_endings(source.into()).into_owned();
        let line_bounds = build_line_bounds(&source);

        Self {
            source,
            serialization: TextSerialization { bom, line_ending },
            line_bounds,
        }
    }
}

/// Replaces each `\r\n` and each other `\r` with `\n`. A text without `\r` stays as it is.
#[must_use]
pub fn normalize_line_endings(source: Cow<'_, str>) -> Cow<'_, str> {
    if !source.contains('\r') {
        return source;
    }

    Cow::Owned(source.replace("\r\n", "\n").replace('\r', "\n"))
}

const BYTE_ORDER_MARK: char = '\u{feff}';

fn detect_line_ending(source: &str) -> LineEnding {
    if source.contains("\r\n") {
        LineEnding::CrLf
    } else if source.contains('\r') {
        LineEnding::Cr
    } else {
        LineEnding::Lf
    }
}

fn build_line_bounds(source: &str) -> Vec<Range<usize>> {
    if source.is_empty() {
        return Vec::new();
    }

    let logical_end = source
        .strip_suffix('\n')
        .map_or(source.len(), |without_newline| without_newline.len());
    if logical_end == 0 {
        return std::iter::once(Range { start: 0, end: 0 }).collect();
    }

    let mut bounds = Vec::new();
    let mut start = 0;
    for (index, byte) in source.as_bytes()[..logical_end].iter().enumerate() {
        if *byte == b'\n' {
            bounds.push(start..index);
            start = index + 1;
        }
    }
    bounds.push(start..logical_end);
    bounds
}

fn serialize_source(source: &str, serialization: &TextSerialization) -> Vec<u8> {
    let encoded = match serialization.line_ending {
        LineEnding::Lf => Cow::Borrowed(source),
        LineEnding::CrLf => Cow::Owned(source.replace('\n', "\r\n")),
        LineEnding::Cr => Cow::Owned(source.replace('\n', "\r")),
    };
    let mut bytes = Vec::with_capacity(encoded.len() + BYTE_ORDER_MARK.len_utf8());
    if serialization.bom {
        bytes.extend_from_slice(&[0xef, 0xbb, 0xbf]);
    }
    bytes.extend_from_slice(encoded.as_bytes());
    bytes
}
