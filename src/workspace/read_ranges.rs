use std::fs::File;
use std::io::Read;
use std::path::Path;

use ovid_native_core::{LineRange, NormalizedText, RenderedLine, WorkControl, WorkStopped};

use crate::workspace::{WorkspaceError, line_hash};

/// Remaining source bytes and rendered bytes of one read.
///
/// A rendered line costs its source bytes, its `N:HH|` prefix, and one line break.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub(crate) struct ReadBudget {
    pub bytes: u64,
    pub rendered: u64,
}

#[derive(Debug)]
pub(crate) struct SelectedTextRead {
    pub lines: Vec<(usize, String)>,
    pub total_lines: usize,
    pub total_bytes: u64,
}

impl ReadBudget {
    /// Takes one line from the budget, or returns `false` when the line does not fit.
    pub(crate) fn take(&mut self, number: usize, source_bytes: u64) -> bool {
        let rendered = source_bytes + u64::from(number.checked_ilog10().unwrap_or(0)) + 6;
        if source_bytes > self.bytes || rendered > self.rendered {
            return false;
        }

        self.bytes -= source_bytes;
        self.rendered -= rendered;
        true
    }
}

pub(crate) fn render_bounded(
    text: &NormalizedText,
    ranges: &[LineRange],
    mut budget: ReadBudget,
) -> Vec<RenderedLine> {
    let mut lines = Vec::new();
    for range in ranges {
        for number in range.start..=range.end {
            let Some(source) = text.get_line(number) else {
                continue;
            };
            if !budget.take(number, source.len() as u64) {
                return lines;
            }
            lines.push(RenderedLine {
                number,
                short_hash: format!(
                    "{:02X}",
                    line_hash::compute_short_line_hash(source.as_bytes())
                ),
                text: source.to_owned(),
            });
        }
    }
    lines
}

pub(crate) fn read_selected_text(
    path: &Path,
    ranges: &[LineRange],
    budget: ReadBudget,
    control: &WorkControl,
) -> Result<SelectedTextRead, WorkspaceError> {
    control.check_stopped().map_err(convert_stopped_error)?;
    let mut file = File::open(path)
        .map_err(|error| WorkspaceError::Read(format!("cannot open file: {error}")))?;
    let total_bytes = file
        .metadata()
        .map_err(|error| WorkspaceError::Read(format!("cannot inspect file: {error}")))?
        .len();
    let mut scanner = SelectedTextScanner::new(ranges, budget);
    let mut validation_carry = Vec::with_capacity(4);
    let mut buffer = [0_u8; 64 * 1024];

    loop {
        control.check_stopped().map_err(convert_stopped_error)?;
        let count = file
            .read(&mut buffer)
            .map_err(|error| WorkspaceError::Read(format!("cannot read file: {error}")))?;
        if count == 0 {
            break;
        }
        let chunk = &buffer[..count];
        if chunk.contains(&0) {
            return Err(WorkspaceError::Binary(
                "workspace file contains binary content. Read it with a command or a tool that converts it to text".to_owned(),
            ));
        }
        validate_utf8_chunk(&mut validation_carry, chunk)?;
        scanner.push(chunk)?;
    }
    if !validation_carry.is_empty() {
        return Err(WorkspaceError::Encoding(
            "workspace file is not valid UTF-8".to_owned(),
        ));
    }
    scanner.finish()?;

    Ok(SelectedTextRead {
        lines: scanner.lines,
        total_lines: scanner.line_number.saturating_sub(1),
        total_bytes,
    })
}

struct SelectedTextScanner<'a> {
    ranges: &'a [LineRange],
    range_index: usize,
    line_number: usize,
    lines: Vec<(usize, String)>,
    current: Vec<u8>,
    remaining: ReadBudget,
    output_full: bool,
    saw_any: bool,
    ends_with_break: bool,
    previous_cr: bool,
}

impl<'a> SelectedTextScanner<'a> {
    fn new(ranges: &'a [LineRange], remaining: ReadBudget) -> Self {
        Self {
            ranges,
            range_index: 0,
            line_number: 1,
            lines: Vec::new(),
            current: Vec::new(),
            remaining,
            output_full: false,
            saw_any: false,
            ends_with_break: false,
            previous_cr: false,
        }
    }

    fn push(&mut self, chunk: &[u8]) -> Result<(), WorkspaceError> {
        for byte in chunk {
            self.saw_any = true;
            if self.previous_cr {
                self.previous_cr = false;
                if *byte == b'\n' {
                    self.ends_with_break = true;
                    continue;
                }
            }
            match *byte {
                b'\r' => {
                    self.finish_line()?;
                    self.previous_cr = true;
                    self.ends_with_break = true;
                }
                b'\n' => {
                    self.finish_line()?;
                    self.ends_with_break = true;
                }
                value => {
                    self.ends_with_break = false;
                    self.push_line_byte(value);
                }
            }
        }
        Ok(())
    }

    fn finish(&mut self) -> Result<(), WorkspaceError> {
        if self.saw_any && !self.ends_with_break {
            self.finish_line()?;
        }
        Ok(())
    }

    fn finish_line(&mut self) -> Result<(), WorkspaceError> {
        if self.is_current_selected() && !self.output_full {
            let source = std::str::from_utf8(&self.current).map_err(|_| {
                WorkspaceError::Encoding("workspace file is not valid UTF-8".to_owned())
            })?;
            let source = if self.line_number == 1 {
                source.strip_prefix('\u{feff}').unwrap_or(source)
            } else {
                source
            };
            if self.remaining.take(self.line_number, source.len() as u64) {
                self.lines.push((self.line_number, source.to_owned()));
            } else {
                self.output_full = true;
            }
        }
        self.current.clear();
        self.line_number = self.line_number.saturating_add(1);
        while self.range_index < self.ranges.len()
            && self.ranges[self.range_index].end < self.line_number
        {
            self.range_index += 1;
        }
        Ok(())
    }

    fn push_line_byte(&mut self, value: u8) {
        if !self.is_current_selected() || self.output_full {
            return;
        }
        let bom_allowance = if self.line_number == 1 { 3 } else { 0 };
        let limit = self.remaining.bytes.min(self.remaining.rendered);
        if self.current.len() as u64 >= limit.saturating_add(bom_allowance) {
            self.current.clear();
            self.output_full = true;
            return;
        }
        self.current.push(value);
    }

    fn is_current_selected(&self) -> bool {
        self.ranges
            .get(self.range_index)
            .is_some_and(|range| range.start <= self.line_number && self.line_number <= range.end)
    }
}

fn validate_utf8_chunk(carry: &mut Vec<u8>, chunk: &[u8]) -> Result<(), WorkspaceError> {
    carry.extend_from_slice(chunk);
    let valid_length = match std::str::from_utf8(carry) {
        Ok(_) => carry.len(),
        Err(error) if error.error_len().is_none() => error.valid_up_to(),
        Err(_) => {
            return Err(WorkspaceError::Encoding(
                "workspace file is not valid UTF-8".to_owned(),
            ));
        }
    };
    carry.drain(..valid_length);
    Ok(())
}

fn convert_stopped_error(stopped: WorkStopped) -> WorkspaceError {
    match stopped {
        WorkStopped::Cancelled => WorkspaceError::Cancelled,
        WorkStopped::Deadline => WorkspaceError::Deadline,
    }
}
