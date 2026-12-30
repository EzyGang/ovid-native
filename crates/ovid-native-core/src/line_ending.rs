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

impl LineEnding {
    /// Returns the characters of the line ending.
    #[must_use]
    pub const fn as_str(self) -> &'static str {
        match self {
            Self::Lf => "\n",
            Self::CrLf => "\r\n",
            Self::Cr => "\r",
        }
    }
}

pub(crate) fn detect_line_ending(source: &str) -> LineEnding {
    if source.contains("\r\n") {
        LineEnding::CrLf
    } else if source.contains('\r') {
        LineEnding::Cr
    } else {
        LineEnding::Lf
    }
}

/// Returns the line ending of each line, or an empty list when all line endings are the same.
pub(crate) fn list_mixed_line_endings(source: &str) -> Vec<LineEnding> {
    if !source.contains('\r') {
        return Vec::new();
    }

    let bytes = source.as_bytes();
    let endings = source
        .match_indices(['\r', '\n'])
        .filter_map(|(index, character)| match character {
            "\r" if bytes.get(index + 1) == Some(&b'\n') => Some(LineEnding::CrLf),
            "\r" => Some(LineEnding::Cr),
            _ if index > 0 && bytes[index - 1] == b'\r' => None,
            _ => Some(LineEnding::Lf),
        })
        .collect::<Vec<_>>();
    if endings.windows(2).all(|pair| pair[0] == pair[1]) {
        return Vec::new();
    }
    endings
}
