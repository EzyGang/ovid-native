use std::collections::HashMap;

use ovid_native_core::{LineEnding, NormalizedText, ObservationReceipt, RenderedLine, Workspace};

use crate::workspace::WorkspaceError;
use crate::workspace::line_hash::compute_short_line_hash;
use crate::workspace::workflows::load_current;

pub(crate) fn observe_source_lines(
    workspace: &Workspace,
    path: &str,
    claims: &[(usize, String)],
    spans: &[(usize, usize, usize, usize)],
    complete_presentation: bool,
) -> Result<(ObservationReceipt, Vec<RenderedLine>), WorkspaceError> {
    let path = workspace.normalize_path(path)?;
    let policy = workspace.get_policy()?;
    let (_, text) = load_current(workspace, &path, &policy.policy)?;
    let mut claimed = HashMap::new();
    for (line, value) in claims {
        if *line == 0 {
            return Err(WorkspaceError::ObservationNotFound(format!(
                "source evidence has an invalid line number: {path}:0"
            )));
        }
        match claimed.insert(*line, value.as_str()) {
            Some(existing) if existing != value => {
                return Err(WorkspaceError::ObservationNotFound(format!(
                    "source evidence has conflicting duplicate lines: {path}:{line}"
                )));
            }
            _ => (),
        }
    }
    validate_spans(&path, &text, &claimed, spans)?;
    if complete_presentation
        && (claimed.len() != text.count_lines()
            || (1..=text.count_lines()).any(|line| !claimed.contains_key(&line)))
    {
        return Err(WorkspaceError::ObservationNotFound(format!(
            "complete source evidence does not cover the current file: {path}"
        )));
    }

    let mut lines = claimed
        .into_iter()
        .map(|(number, value)| {
            let current = text.get_line(number).ok_or_else(|| {
                WorkspaceError::Stale(format!(
                    "source evidence line no longer exists: {path}:{number}"
                ))
            })?;
            if current != value {
                return Err(WorkspaceError::Stale(format!(
                    "source evidence changed before presentation: {path}:{number}"
                )));
            }
            Ok(RenderedLine {
                number,
                short_hash: format!("{:02X}", compute_short_line_hash(current.as_bytes())),
                text: current.to_owned(),
            })
        })
        .collect::<Result<Vec<_>, WorkspaceError>>()?;
    lines.sort_unstable_by_key(|line| line.number);
    let generation = workspace.get_file_generation(&path)?;
    let receipt = workspace.lock_observations()?.record(
        &path,
        &text,
        generation,
        &lines,
        complete_presentation,
        (
            policy.policy.max_observation_entries,
            policy.policy.max_observation_store_bytes,
        ),
    )?;
    Ok((receipt, lines))
}

fn validate_spans(
    path: &str,
    text: &NormalizedText,
    claimed: &HashMap<usize, &str>,
    spans: &[(usize, usize, usize, usize)],
) -> Result<(), WorkspaceError> {
    for &(start_line, start_byte, end_line, end_byte) in spans {
        let end_byte = normalize_terminal_span_end(text, end_line, end_byte);
        let is_valid = start_line <= end_line
            && start_byte <= end_byte
            && is_character_boundary(text, start_line, start_byte)
            && is_character_boundary(text, end_line, end_byte)
            && (start_line..=end_line).all(|line| claimed.contains_key(&line));
        if !is_valid {
            return Err(WorkspaceError::ObservationNotFound(format!(
                "source evidence has an invalid UTF-8 span: {path}:{start_line}"
            )));
        }
    }
    Ok(())
}

/// Returns `true` when the file offset `byte` is in `line` or at its end, and starts a character.
fn is_character_boundary(text: &NormalizedText, line: usize, byte: usize) -> bool {
    let (Some(source), Some(bounds)) = (text.get_line(line), text.get_serialized_line_bounds(line))
    else {
        return false;
    };
    byte.checked_sub(bounds.start)
        .is_some_and(|offset| source.is_char_boundary(offset))
}

fn normalize_terminal_span_end(text: &NormalizedText, end_line: usize, end_byte: usize) -> usize {
    let Some(bounds) = text.get_serialized_line_bounds(end_line) else {
        return end_byte;
    };
    let ending_bytes = match text.serialization.line_ending {
        LineEnding::CrLf => 2,
        LineEnding::Lf | LineEnding::Cr => 1,
    };

    if bounds.end < end_byte && end_byte <= bounds.end.saturating_add(ending_bytes) {
        return bounds.end;
    }

    end_byte
}
