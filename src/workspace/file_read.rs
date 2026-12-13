use std::{fs, path::Path};

use ovid_native_core::{
    Cancellation, LineRange, NormalizedText, RenderedLine, WorkControl, Workspace,
    normalize_relative, resolve_contained_file,
};

use crate::workspace::read_ranges::{self, ReadBudget, render_bounded};
use crate::workspace::{
    ReadExtent, WorkspaceBytesRead, WorkspaceError, WorkspaceFileRead, WorkspaceTextSerialization,
    line_hash, read_content,
};

/// Reads and observes one file. `max_rendered` bounds the rendered lines, as `ReadBudget` counts them.
pub(crate) fn read_file(
    workspace: &Workspace,
    path: &str,
    ranges: &[LineRange],
    max_rendered: Option<u64>,
) -> Result<WorkspaceFileRead, WorkspaceError> {
    workspace.ensure_open()?;
    let path = normalize_relative(path)?;
    let policy = workspace.get_policy()?;
    let target = resolve_contained_file(workspace.root(), &path)?;
    let metadata = fs::metadata(&target)
        .map_err(|error| WorkspaceError::Read(format!("cannot inspect {path}: {error}")))?;
    let control = WorkControl::new(Cancellation::new(), None);
    let observation_limit = policy.policy.max_observation_file_bytes;
    let budget = ReadBudget {
        bytes: policy.policy.max_read_bytes,
        rendered: max_rendered.unwrap_or(u64::MAX),
    };
    let normalized_ranges = normalize_read_ranges(ranges, usize::MAX)?;
    if metadata.len() > observation_limit {
        return read_unobserved_file(
            &path,
            &target,
            &normalized_ranges,
            budget,
            observation_limit,
            &control,
        );
    }

    let content = read_content(
        &target,
        ReadExtent::Complete {
            max_bytes: observation_limit,
        },
        &control,
    )?;
    if !content.complete {
        return read_unobserved_file(
            &path,
            &target,
            &normalized_ranges,
            budget,
            observation_limit,
            &control,
        );
    }
    let total_bytes = content.total_bytes;
    let text = NormalizedText::decode(content.bytes)?;
    let total_lines = text.count_lines();
    let normalized_ranges = normalize_read_ranges(ranges, total_lines)?;
    let lines = render_bounded(&text, &normalized_ranges, budget);
    let visible_ranges = collect_ranges_from_rendered(&lines);
    let complete_presentation = total_lines == lines.len()
        && (total_lines == 0
            || visible_ranges
                == vec![LineRange {
                    start: 1,
                    end: total_lines,
                }]);
    let generation = workspace.get_file_generation(&path)?;
    let observation = Some(workspace.lock_observations()?.record(
        &path,
        &text,
        generation,
        &lines,
        complete_presentation,
        (
            policy.policy.max_observation_entries,
            policy.policy.max_observation_store_bytes,
        ),
    )?);
    let serialization = Some(WorkspaceTextSerialization {
        bom: text.serialization.bom,
        line_ending: text.serialization.line_ending,
        terminal_newline: text.source.ends_with('\n'),
    });

    Ok(WorkspaceFileRead {
        path: path.to_owned(),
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

/// Reads a contained file and records no observation. `Complete` rejects a file over `max_bytes` before it reads.
pub(crate) fn read_bytes(
    workspace: &Workspace,
    path: &str,
    extent: ReadExtent,
) -> Result<WorkspaceBytesRead, WorkspaceError> {
    workspace.ensure_open()?;
    let path = normalize_relative(path)?;
    let target = resolve_contained_file(workspace.root(), &path)?;
    let size = fs::metadata(&target)
        .map_err(|error| WorkspaceError::Read(format!("cannot inspect {path}: {error}")))?
        .len();
    if let ReadExtent::Complete { max_bytes } = extent
        && size > max_bytes
    {
        return Err(WorkspaceError::Limit(format!(
            "{path} has {size} bytes, over the read limit of {max_bytes} bytes"
        )));
    }

    let control = WorkControl::new(Cancellation::new(), None);
    let content = read_content(&target, extent, &control)?;
    Ok(WorkspaceBytesRead {
        path: path.to_owned(),
        bytes: content.bytes,
        size: content.total_bytes,
    })
}

fn read_unobserved_file(
    path: &str,
    target: &Path,
    ranges: &[LineRange],
    budget: ReadBudget,
    observation_limit: u64,
    control: &WorkControl,
) -> Result<WorkspaceFileRead, WorkspaceError> {
    let selected = read_ranges::read_selected_text(target, ranges, budget, control)?;
    let lines = selected
        .lines
        .into_iter()
        .map(|(number, text)| RenderedLine {
            number,
            short_hash: format!(
                "{:02X}",
                line_hash::compute_short_line_hash(text.as_bytes())
            ),
            text,
        })
        .collect();

    Ok(WorkspaceFileRead {
        path: path.to_owned(),
        observation: None,
        lines,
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

fn collect_ranges_from_rendered(lines: &[RenderedLine]) -> Vec<LineRange> {
    let mut ranges: Vec<LineRange> = Vec::new();
    for line in lines {
        match ranges.last_mut() {
            Some(range) if line.number == range.end.saturating_add(1) => range.end = line.number,
            _ => ranges.push(LineRange {
                start: line.number,
                end: line.number,
            }),
        }
    }
    ranges
}
