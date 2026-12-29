use std::fs;
use std::path::PathBuf;

use ovid_native_core::{
    Authorization, EditSpan, NormalizedText, ObservationReceipt, RenderedLine, Workspace,
    WorkspacePolicy, compute_sha256, resolve_contained_file,
};

use crate::workspace::WorkspaceError;

pub(crate) fn resolve_observation(
    workspace: &Workspace,
    path: &str,
    tag: &str,
) -> Result<ObservationReceipt, WorkspaceError> {
    validate_observed_lines(workspace, path, tag, &[])
}

pub(crate) fn validate_observed_lines(
    workspace: &Workspace,
    path: &str,
    tag: &str,
    lines: &[usize],
) -> Result<ObservationReceipt, WorkspaceError> {
    let path = workspace.normalize_path(path)?;
    let policy = workspace.get_policy()?.policy;
    let (_, text) = load_current(workspace, &path, &policy)?;
    let digest = compute_sha256(text.source.as_bytes());
    let authorization = workspace
        .lock_observations()?
        .resolve(&path, tag, &digest)?;
    authorization.require_lines(&path, &text, &lines.iter().copied().collect())?;
    Ok(authorization.receipt)
}

/// Records the `lines` of the current file content that a result shows.
pub(crate) fn record_lines(
    workspace: &Workspace,
    policy: &WorkspacePolicy,
    path: &str,
    text: &NormalizedText,
    lines: &[RenderedLine],
    complete_presentation: bool,
) -> Result<ObservationReceipt, WorkspaceError> {
    let generation = workspace.get_file_generation(path)?;
    Ok(workspace.lock_observations()?.record(
        path,
        text,
        generation,
        lines,
        complete_presentation,
        get_retention(policy),
    )?)
}

/// Returns the maximum number of observations and of their bytes, as the ledger takes them.
pub(crate) fn get_retention(policy: &WorkspacePolicy) -> (usize, usize) {
    (
        policy.max_observation_entries,
        policy.max_observation_store_bytes,
    )
}

pub(crate) fn find_edit_span(before: &str, after: &str) -> Option<EditSpan> {
    if before == after {
        return None;
    }
    let old_count = before.lines().count();
    let new_count = after.lines().count();
    let prefix = before
        .lines()
        .zip(after.lines())
        .take_while(|(left, right)| left == right)
        .count();
    let suffix = before
        .lines()
        .rev()
        .zip(after.lines().rev())
        .take(old_count.min(new_count) - prefix)
        .take_while(|(left, right)| left == right)
        .count();
    Some(EditSpan {
        start: prefix + 1,
        old_end: old_count - suffix,
        new_end: new_count - suffix,
    })
}

/// Pairs the authorization of an edit with its span, so the lines outside the span stay observed.
pub(crate) fn carry_observation(
    authorization: Authorization,
    before: &str,
    after: &str,
) -> Option<Box<(Authorization, EditSpan)>> {
    find_edit_span(before, after).map(|span| Box::new((authorization, span)))
}

/// Loads a file whose every line the agent saw. Returns its path, text and digest.
pub(crate) fn load_complete_file(
    workspace: &Workspace,
    path: &str,
    policy: &WorkspacePolicy,
) -> Result<(PathBuf, NormalizedText, String), WorkspaceError> {
    let (target, current) = load_current(workspace, path, policy)?;
    let before = compute_sha256(current.source.as_bytes());
    workspace
        .lock_observations()?
        .authorize_current(path, &before)?
        .require_complete(path)?;
    Ok((target, current, before))
}

pub(crate) fn load_current(
    workspace: &Workspace,
    path: &str,
    policy: &WorkspacePolicy,
) -> Result<(PathBuf, NormalizedText), WorkspaceError> {
    let target = resolve_contained_file(workspace.root(), path)?;
    let check_size = |size: u64| {
        if size > policy.max_observation_file_bytes {
            return Err(WorkspaceError::Limit(format!(
                "workspace file exceeds observation limit: {path} ({size} > {})",
                policy.max_observation_file_bytes
            )));
        }
        Ok(())
    };
    let metadata = fs::metadata(&target)
        .map_err(|error| WorkspaceError::Read(format!("cannot inspect {path}: {error}")))?;
    check_size(metadata.len())?;
    let bytes = fs::read(&target)
        .map_err(|error| WorkspaceError::Read(format!("cannot read {path}: {error}")))?;
    check_size(bytes.len() as u64)?;
    Ok((target, NormalizedText::decode(bytes)?))
}
