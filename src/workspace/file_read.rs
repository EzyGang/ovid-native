use std::fs;
use std::path::Path;

use ovid_native_core::{
    Cancellation, LineRange, NormalizedText, WorkControl, Workspace, resolve_contained_file,
};

use crate::workspace::line_hash::render_line;
use crate::workspace::read_ranges::{ReadBudget, read_selected_text, render_bounded};
use crate::workspace::workflows::record_lines;
use crate::workspace::{
    WorkspaceBytesRead, WorkspaceError, WorkspaceFileRead, WorkspaceTextSerialization, read_content,
};

/// Reads and observes one file. `max_rendered` bounds the rendered lines, as `ReadBudget` counts them.
pub(crate) fn read_file(
    workspace: &Workspace,
    path: &str,
    ranges: &[LineRange],
    max_rendered: Option<u64>,
) -> Result<WorkspaceFileRead, WorkspaceError> {
    workspace.ensure_open()?;
    let path = workspace.normalize_path(path)?;
    let policy = workspace.get_policy()?.policy;
    let target = resolve_contained_file(workspace.root(), &path)?;
    let metadata = fs::metadata(&target)
        .map_err(|error| WorkspaceError::Read(format!("cannot inspect {path}: {error}")))?;
    let control = WorkControl::new(Cancellation::new(), None);
    let observation_limit = policy.max_observation_file_bytes;
    let budget = ReadBudget {
        bytes: policy.max_read_bytes,
        rendered: max_rendered.unwrap_or(u64::MAX),
    };
    let requested_ranges = normalize_read_ranges(ranges, usize::MAX)?;
    let content = if metadata.len() <= observation_limit {
        Some(read_content(&target, observation_limit, &control)?)
    } else {
        None
    };
    // The file can grow after the first check.
    let Some(content) = content.filter(|content| content.complete) else {
        return read_unobserved_file(
            path,
            &target,
            &requested_ranges,
            budget,
            observation_limit,
            &control,
        );
    };

    let total_bytes = content.total_bytes;
    let text = NormalizedText::decode(content.bytes)?;
    let total_lines = text.count_lines();
    let lines = render_bounded(&text, &normalize_read_ranges(ranges, total_lines)?, budget);
    let complete_presentation = lines.len() == total_lines;
    let observation = Some(record_lines(
        workspace,
        &policy,
        &path,
        &text,
        &lines,
        complete_presentation,
    )?);
    let serialization = Some(WorkspaceTextSerialization {
        bom: text.serialization.bom,
        line_ending: text.serialization.line_ending,
        terminal_newline: text.source.ends_with('\n'),
    });

    Ok(WorkspaceFileRead {
        path,
        observation,
        lines,
        total_lines,
        complete_presentation,
        editable: true,
        total_bytes,
        observation_limit,
        serialization,
    })
}

/// Reads the bytes of a file and records no observation. A file over `max_bytes` gives its first
/// bytes with `prefix`, and an error before the read without it.
pub(crate) fn read_bytes(
    workspace: &Workspace,
    path: &str,
    max_bytes: u64,
    prefix: bool,
) -> Result<WorkspaceBytesRead, WorkspaceError> {
    workspace.ensure_open()?;
    let path = workspace.normalize_path(path)?;
    let target = resolve_contained_file(workspace.root(), &path)?;
    let size = fs::metadata(&target)
        .map_err(|error| WorkspaceError::Read(format!("cannot inspect {path}: {error}")))?
        .len();
    if !prefix && size > max_bytes {
        return Err(WorkspaceError::Limit(format!(
            "{path} has {size} bytes, over the read limit of {max_bytes} bytes"
        )));
    }

    let control = WorkControl::new(Cancellation::new(), None);
    let content = read_content(&target, max_bytes, &control)?;
    Ok(WorkspaceBytesRead {
        path,
        bytes: content.bytes,
        size: content.total_bytes,
    })
}

fn read_unobserved_file(
    path: String,
    target: &Path,
    ranges: &[LineRange],
    budget: ReadBudget,
    observation_limit: u64,
    control: &WorkControl,
) -> Result<WorkspaceFileRead, WorkspaceError> {
    let selected = read_selected_text(target, ranges, budget, control)?;
    Ok(WorkspaceFileRead {
        path,
        observation: None,
        lines: selected
            .lines
            .into_iter()
            .map(|(number, text)| render_line(number, text))
            .collect(),
        total_lines: selected.total_lines,
        complete_presentation: false,
        editable: false,
        total_bytes: selected.total_bytes,
        observation_limit,
        serialization: None,
    })
}

fn normalize_read_ranges(
    ranges: &[LineRange],
    total_lines: usize,
) -> Result<Vec<LineRange>, WorkspaceError> {
    if ranges.is_empty() {
        return Ok(if total_lines == 0 {
            Vec::new()
        } else {
            vec![LineRange {
                start: 1,
                end: total_lines,
            }]
        });
    }

    let mut normalized = ranges
        .iter()
        .map(|range| {
            if range.start == 0 || range.end < range.start {
                return Err(WorkspaceError::Read(
                    "workspace read ranges must be one-based and ordered".to_owned(),
                ));
            }
            Ok(LineRange {
                start: range.start,
                end: range.end.min(total_lines),
            })
        })
        .collect::<Result<Vec<_>, _>>()?;
    normalized.retain(|range| range.start <= total_lines);
    normalized.sort_by_key(|range| range.start);
    let mut merged: Vec<LineRange> = Vec::new();
    for range in normalized {
        match merged.last_mut() {
            Some(previous) if range.start <= previous.end => {
                return Err(WorkspaceError::Read(
                    "workspace read ranges cannot overlap".to_owned(),
                ));
            }
            Some(previous) if range.start == previous.end.saturating_add(1) => {
                previous.end = range.end;
            }
            _ => merged.push(range),
        }
    }
    Ok(merged)
}
