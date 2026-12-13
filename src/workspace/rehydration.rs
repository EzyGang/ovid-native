use ovid_native_core::{RenderedLine, Workspace, compute_sha256, normalize_relative};

use crate::workspace::WorkspaceError;
use crate::workspace::line_hash::compute_short_line_hash;
use crate::workspace::workflows::load_current;

/// Outcome of one persisted receipt rehydration.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub(crate) enum RehydrationStatus {
    /// The ledger now authorizes the given lines of the unchanged file.
    Restored,
    /// The file changed, is unreadable, or no longer has a given line. Nothing was recorded.
    Stale,
    /// Recording would evict a retained observation. Nothing was recorded.
    Skipped,
}

pub(crate) fn rehydrate_observation(
    workspace: &Workspace,
    path: &str,
    content_sha256: &str,
    line_numbers: &[usize],
    complete_presentation: bool,
) -> Result<RehydrationStatus, WorkspaceError> {
    workspace.ensure_open()?;
    let policy = workspace.get_policy()?.policy;
    let Ok(path) = normalize_relative(path) else {
        return Ok(RehydrationStatus::Stale);
    };
    let Ok((_, text)) = load_current(workspace, &path, &policy) else {
        return Ok(RehydrationStatus::Stale);
    };
    if compute_sha256(text.source.as_bytes()) != content_sha256 {
        return Ok(RehydrationStatus::Stale);
    }

    let mut numbers = line_numbers.to_vec();
    numbers.sort_unstable();
    numbers.dedup();
    let lines = numbers
        .into_iter()
        .map(|number| {
            text.get_line(number).map(|source| RenderedLine {
                number,
                short_hash: format!("{:02X}", compute_short_line_hash(source.as_bytes())),
                text: source.to_owned(),
            })
        })
        .collect::<Option<Vec<_>>>();
    let Some(lines) = lines else {
        return Ok(RehydrationStatus::Stale);
    };

    let retention = (
        policy.max_observation_entries,
        policy.max_observation_store_bytes,
    );
    let generation = workspace.get_file_generation(&path)?;
    let mut ledger = workspace.lock_observations()?;
    if !ledger.has_room(&path, content_sha256, &lines, retention) {
        return Ok(RehydrationStatus::Skipped);
    }
    let complete = complete_presentation && lines.len() == text.count_lines();
    ledger.record(&path, &text, generation, &lines, complete, retention)?;
    Ok(RehydrationStatus::Restored)
}
