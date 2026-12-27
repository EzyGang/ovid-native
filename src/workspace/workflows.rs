use std::fs;
use std::path::PathBuf;

use ovid_native_core::{
    Authorization, EditSpan, LineRange, NormalizedText, ObservationReceipt, Workspace,
    WorkspacePolicy, compute_sha256, resolve_contained_file,
};

use crate::files::MutationContext;
use crate::workspace::read_ranges::{ReadBudget, render_bounded};
use crate::workspace::{EditResult, FileChange, FileDiff, PostEditSource, WorkspaceError};

pub(crate) struct RecordedEdit {
    file_generation: u64,
    revision: u64,
    post: Option<PostEditSource>,
}

pub(crate) fn resolve_observation(
    workspace: &Workspace,
    path: &str,
    tag: &str,
) -> Result<ObservationReceipt, WorkspaceError> {
    let path = workspace.normalize_path(path)?;
    let policy = workspace.get_policy()?;
    let (_, text) = load_current(workspace, &path, &policy.policy)?;
    let digest = compute_sha256(text.source.as_bytes());
    Ok(workspace
        .lock_observations()?
        .resolve(&path, tag, &digest)?
        .receipt)
}

pub(crate) fn validate_observed_lines(
    workspace: &Workspace,
    path: &str,
    tag: &str,
    lines: &[usize],
) -> Result<ObservationReceipt, WorkspaceError> {
    let path = workspace.normalize_path(path)?;
    let policy = workspace.get_policy()?;
    let (_, text) = load_current(workspace, &path, &policy.policy)?;
    let digest = compute_sha256(text.source.as_bytes());
    let authorization = workspace
        .lock_observations()?
        .resolve(&path, tag, &digest)?;
    authorization.require_lines(&path, &text, &lines.iter().copied().collect())?;
    Ok(authorization.receipt)
}

pub(crate) fn record_post_edit(
    workspace: &Workspace,
    path: &str,
    text: &NormalizedText,
    generation: u64,
    changed: Option<LineRange>,
    carried: Option<(&Authorization, EditSpan)>,
    policy: &WorkspacePolicy,
) -> Result<Option<PostEditSource>, WorkspaceError> {
    if text.source.len() as u64 > policy.max_observation_file_bytes {
        return Ok(None);
    }
    let range = changed.or_else(|| {
        (text.count_lines() > 0).then_some(LineRange {
            start: 1,
            end: text.count_lines(),
        })
    });
    let ranges = range.into_iter().collect::<Vec<_>>();
    let budget = ReadBudget {
        bytes: policy.max_read_bytes,
        rendered: u64::MAX,
    };
    let lines = render_bounded(text, &ranges, budget);
    let complete_presentation = lines.len() == text.count_lines();
    let retention = (
        policy.max_observation_entries,
        policy.max_observation_store_bytes,
    );
    let mut ledger = workspace.lock_observations()?;
    let observation = match carried {
        Some(carried) => {
            ledger.record_carried(path, text, generation, &lines, carried, retention)?
        }
        None => ledger.record(
            path,
            text,
            generation,
            &lines,
            complete_presentation,
            retention,
        )?,
    };

    Ok(Some(PostEditSource {
        path: path.to_owned(),
        observation,
        lines,
        complete_presentation,
    }))
}

pub(crate) fn record_edit(
    workspace: &Workspace,
    path: &str,
    text: &NormalizedText,
    changed: Option<LineRange>,
    carried: Option<(&Authorization, EditSpan)>,
    policy: &WorkspacePolicy,
) -> Result<RecordedEdit, WorkspaceError> {
    let (file_generation, revision) = workspace.mark_file_changed(path)?;
    let post = record_post_edit(
        workspace,
        path,
        text,
        file_generation,
        changed,
        carried,
        policy,
    )?;
    Ok(RecordedEdit {
        file_generation,
        revision,
        post,
    })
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
    let metadata = fs::metadata(&target)
        .map_err(|error| WorkspaceError::Read(format!("cannot inspect {path}: {error}")))?;
    if metadata.len() > policy.max_observation_file_bytes {
        return Err(WorkspaceError::Limit(format!(
            "workspace file exceeds observation limit: {path} ({} > {})",
            metadata.len(),
            policy.max_observation_file_bytes
        )));
    }
    let bytes = fs::read(&target)
        .map_err(|error| WorkspaceError::Read(format!("cannot read {path}: {error}")))?;
    if bytes.len() as u64 > policy.max_observation_file_bytes {
        return Err(WorkspaceError::Limit(format!(
            "workspace file exceeds observation limit: {path} ({} > {})",
            bytes.len(),
            policy.max_observation_file_bytes
        )));
    }
    Ok((target, NormalizedText::decode(bytes)?))
}

pub(crate) fn build_edit_result(
    context: &MutationContext,
    changes: Vec<FileChange>,
    post_edit_sources: Vec<PostEditSource>,
    matching_strategy: Option<String>,
    confidence: Option<f64>,
) -> EditResult {
    EditResult {
        mode: context.mode.clone(),
        mode_generation: context.mode_generation,
        policy_generation: context.policy_generation,
        changes,
        post_edit_sources,
        preflight_complete: true,
        commit_complete: true,
        matching_strategy,
        confidence,
    }
}

impl RecordedEdit {
    pub(crate) fn into_change(
        self,
        path: String,
        operation: &str,
        destination: Option<String>,
        before_sha256: Option<String>,
        after_sha256: String,
        diff: Option<FileDiff>,
    ) -> (FileChange, Option<PostEditSource>) {
        let change = FileChange {
            path,
            operation: operation.to_owned(),
            destination,
            before_sha256,
            after_sha256: Some(after_sha256),
            observation: self.post.as_ref().map(|source| source.observation.clone()),
            file_generation: self.file_generation,
            revision: self.revision,
            diff,
        };
        (change, self.post)
    }
}
