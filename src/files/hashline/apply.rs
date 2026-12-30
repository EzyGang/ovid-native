use std::cmp::Reverse;
use std::ops::Range;

use ovid_native_core::NormalizedText;

use crate::files::hashline::types::{
    EditAction, HashlineRegister, HashlineRegisters, ResolvedEdit,
};
use crate::files::line_endings::LineEndings;
use crate::workspace::WorkspaceError;

struct PendingEdit {
    lines: Range<usize>,
    body: Vec<String>,
    /// Whether the text ends with a line break after an edit of its last line.
    trailing_newline: Option<bool>,
}

/// Returns the new text of a file with its line endings, and fills the registers that its statements cut.
pub(crate) fn apply_edits<'t>(
    current: &'t NormalizedText,
    edits: &[ResolvedEdit],
    registers: &mut HashlineRegisters,
) -> Result<(String, LineEndings<'t>), WorkspaceError> {
    let mut trailing_newline = current.source.ends_with('\n');
    let mut lines = (1..=current.count_lines())
        .filter_map(|number| current.get_line(number))
        .collect::<Vec<_>>();
    let mut pending = Vec::with_capacity(edits.len());
    for ResolvedEdit {
        lines: range,
        action,
    } in edits
    {
        let (body, trailing_newline) = match action {
            EditAction::Write(body) => (body.clone(), None),
            EditAction::Paste(name) => {
                let register = registers.find(name.as_deref())?;
                (register.lines.clone(), Some(register.trailing_newline))
            }
            EditAction::Cut(name) => {
                let reaches_end = range.end == lines.len();
                let register = HashlineRegister {
                    lines: lines[range.clone()]
                        .iter()
                        .map(|line| (*line).to_owned())
                        .collect(),
                    trailing_newline: !reaches_end || trailing_newline,
                };
                registers.store(name.clone(), register);
                // The line before the cut had a line break, so the text now ends with it.
                let keeps_line_break = reaches_end && !trailing_newline && range.start > 0;
                (Vec::new(), keeps_line_break.then_some(true))
            }
        };
        pending.push(PendingEdit {
            lines: range.clone(),
            body,
            trailing_newline,
        });
    }

    // The last edit goes first, so the line numbers of the other edits stay correct. Of two edits at one place, the
    // removal goes first, so it cannot remove an inserted line. Of two insertions, the last statement goes first, so
    // the bodies keep their order.
    pending.reverse();
    pending.sort_by_key(|edit| (Reverse(edit.lines.start), edit.lines.is_empty()));
    let mut endings = LineEndings::new(current);
    for edit in &pending {
        if edit.lines.end == lines.len()
            && let Some(value) = edit.trailing_newline
        {
            trailing_newline = value;
        }
        let body = edit.body.iter().map(String::as_str).collect::<Vec<_>>();
        endings.replace_lines(edit.lines.start, &lines[edit.lines.clone()], &body);
        lines.splice(edit.lines.clone(), body);
    }
    let mut source = lines.join("\n");
    if trailing_newline && !lines.is_empty() {
        source.push('\n');
    }
    Ok((source, endings))
}

impl HashlineRegisters {
    fn find(&self, name: Option<&str>) -> Result<&HashlineRegister, WorkspaceError> {
        match name {
            Some(name) => self.named.get(name).ok_or_else(|| {
                WorkspaceError::Patch(format!("Hashline register is unavailable: @{name}"))
            }),
            None => self.anonymous.as_ref().ok_or_else(|| {
                WorkspaceError::Patch("anonymous Hashline register is unavailable".to_owned())
            }),
        }
    }

    fn store(&mut self, name: Option<String>, register: HashlineRegister) {
        match name {
            Some(name) => {
                self.named.insert(name, register);
            }
            None => self.anonymous = Some(register),
        }
    }
}
