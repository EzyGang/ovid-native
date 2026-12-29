use std::collections::HashMap;
use std::ops::Range;
use std::path::PathBuf;

use ovid_native_core::{Authorization, EditSpan, NormalizedText};

use crate::workspace::{FileDiff, FileIdentity};

/// One statement of a section. `kind` has the name that the Python parser gives, for example
/// `put_range`.
#[derive(Clone, Debug, Default)]
pub(crate) struct HashlineOperation {
    pub kind: String,
    pub start: Option<usize>,
    pub start_hash: Option<String>,
    pub end: Option<usize>,
    pub end_hash: Option<String>,
    pub body: Vec<String>,
    pub register: Option<String>,
    pub destination: Option<String>,
}

#[derive(Clone, Debug)]
pub(crate) struct HashlineSection {
    pub path: String,
    pub tag: String,
    pub operations: Vec<HashlineOperation>,
}

#[derive(Clone, Debug, Eq, PartialEq)]
pub(crate) struct HashlineRegister {
    pub lines: Vec<String>,
    pub trailing_newline: bool,
}

/// The registers that the statements of one patch share. A patch cannot use the anonymous
/// register of an earlier patch.
#[derive(Debug)]
pub(crate) struct HashlineRegisters {
    pub named: HashMap<String, HashlineRegister>,
    pub anonymous: Option<HashlineRegister>,
}

/// The effect of one statement on the lines of the old text.
#[derive(Clone, Debug)]
pub(crate) struct ResolvedEdit {
    /// The zero-based lines that the statement removes. An empty range is the place of an insertion.
    pub lines: Range<usize>,
    pub action: EditAction,
}

#[derive(Clone, Debug)]
pub(crate) enum EditAction {
    Write(Vec<String>),
    Paste(Option<String>),
    Cut(Option<String>),
}

/// A file whose complete change is known and checked, but not on the disk.
#[derive(Debug)]
pub(crate) struct HashlineFilePlan {
    pub path: String,
    pub target: PathBuf,
    pub identity: FileIdentity,
    pub before: String,
    pub effect: HashlineEffect,
    /// The new content for the disk, or `None` when the content stays.
    pub bytes: Option<Vec<u8>>,
    /// The new text, or `None` for a delete.
    pub text: Option<NormalizedText>,
    pub carried: Option<Box<(Authorization, EditSpan)>>,
    pub diff: FileDiff,
}

#[derive(Clone, Debug, Eq, PartialEq)]
pub(crate) enum HashlineEffect {
    Update,
    Delete,
    Move(String),
}

impl HashlineOperation {
    /// Formats the statement without its body and register, with the given `line:hash` anchors.
    pub(crate) fn format_statement(&self, start: &str, end: &str) -> String {
        let keyword = if self.kind.starts_with("cut") {
            "CUT"
        } else {
            "PUT"
        };
        let locator = match self.kind.as_str() {
            "put_range" | "cut_range" if self.end != self.start => format!("{start}.={end}"),
            "put_block" | "cut_block" => format!("{start}*"),
            "put_before" => format!("<{start}"),
            "put_after" => format!(">{start}"),
            "put_after_block" => format!(">{start}*"),
            _ => start.to_owned(),
        };
        format!("{keyword} {locator}")
    }
}

impl HashlineEffect {
    pub(crate) const fn as_str(&self) -> &'static str {
        match self {
            Self::Update => "update",
            Self::Delete => "delete",
            Self::Move(_) => "move",
        }
    }
}
