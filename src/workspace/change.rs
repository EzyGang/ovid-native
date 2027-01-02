use std::path::Path;

use ovid_native_core::{
    Authorization, EditSpan, LineRange, NormalizedText, ObservationReceipt, RenderedLine,
    Workspace, WorkspacePolicy, compute_sha256,
};

use crate::files::MutationContext;
use crate::workspace::journal::{
    JournalEntry, begin_mutation, build_staging_name, finish_mutation, mark_landed,
};
use crate::workspace::read_ranges::{ReadBudget, render_bounded};
use crate::workspace::workflows::get_retention;
use crate::workspace::{FileDiff, WorkspaceError};

#[derive(Clone, Debug)]
pub(crate) struct EditResult {
    pub mode: String,
    pub mode_generation: u64,
    pub policy_generation: u64,
    pub changes: Vec<FileChange>,
    pub post_edit_sources: Vec<PostEditSource>,
    pub preflight_complete: bool,
    pub commit_complete: bool,
    pub matching_strategy: Option<&'static str>,
    pub confidence: Option<f64>,
}

#[derive(Clone, Debug)]
pub(crate) struct FileChange {
    pub path: String,
    pub operation: &'static str,
    pub destination: Option<String>,
    pub before_sha256: Option<String>,
    pub after_sha256: Option<String>,
    pub observation: Option<ObservationReceipt>,
    pub file_generation: u64,
    pub revision: u64,
    /// `None` when the old file is not a text that Ovid can read.
    pub diff: Option<FileDiff>,
}

/// The lines of the new text that the result shows, under their new observation tag.
#[derive(Clone, Debug)]
pub(crate) struct PostEditSource {
    pub path: String,
    pub observation: ObservationReceipt,
    pub lines: Vec<RenderedLine>,
    pub complete_presentation: bool,
}

/// One file effect that is on the disk, before the workspace knows it.
#[derive(Debug, Default)]
pub(crate) struct LandedChange {
    pub path: String,
    pub operation: &'static str,
    pub destination: Option<String>,
    pub before_sha256: Option<String>,
    /// The new text, or `None` after a delete.
    pub text: Option<NormalizedText>,
    /// The new lines to show, or `None` for the complete text.
    pub shown: Option<LineRange>,
    /// The observed lines outside this span stay observed.
    pub carried: Option<Box<(Authorization, EditSpan)>>,
    pub diff: Option<FileDiff>,
}

/// Commits `plans` in order under one mutation record and records each landed file.
///
/// `describe` gives the record entry of a plan and the file whose bytes recovery needs. `commit`
/// receives a plan and the staging folder name that its entry reserves. A failure or a cancellation
/// after the first landed file returns [`WorkspaceError::PartialCommit`].
pub(crate) fn commit_journaled<T, F>(
    workspace: &Workspace,
    context: &MutationContext,
    plans: Vec<T>,
    describe: fn(&T) -> (JournalEntry, Option<&Path>),
    commit: F,
) -> Result<EditResult, WorkspaceError>
where
    F: Fn(T, Option<&str>) -> Result<LandedChange, WorkspaceError>,
{
    let entries = plans.iter().map(describe).collect::<Vec<_>>();
    let paths = entries
        .iter()
        .map(|(entry, _)| entry.path.clone())
        .collect::<Vec<_>>();
    let journal = begin_mutation(workspace, entries)?;
    let commit_plans = || {
        let mut changes = Vec::with_capacity(plans.len());
        let mut posts = Vec::new();
        for (index, plan) in plans.into_iter().enumerate() {
            let staging = journal
                .as_ref()
                .map(|journal| build_staging_name(&journal.id, index));
            let recorded = context
                .ensure_active()
                .and_then(|()| commit(plan, staging.as_deref()))
                .and_then(|landed| record_change(workspace, &context.policy, landed));
            let (change, post) = match recorded {
                Ok(recorded) => recorded,
                Err(WorkspaceError::PartialCommit {
                    landed,
                    pending,
                    changes: started,
                }) => {
                    changes.extend(started);
                    return Err(WorkspaceError::PartialCommit {
                        landed: [&paths[..index], &landed].concat(),
                        pending: [&pending, &paths[index + 1..]].concat(),
                        changes,
                    });
                }
                Err(error) if index == 0 => return Err(error),
                Err(_) => {
                    return Err(WorkspaceError::PartialCommit {
                        landed: paths[..index].to_vec(),
                        pending: paths[index..].to_vec(),
                        changes,
                    });
                }
            };
            changes.push(change);
            posts.extend(post);
            mark_landed(journal.as_ref(), index);
        }
        Ok((changes, posts))
    };
    let committed = commit_plans();
    let (changes, posts) = finish_mutation(journal, committed)?;
    Ok(build_edit_result(context, changes, posts))
}

/// Records the one landed file of a mutation without a mutation record.
pub(crate) fn build_single_change_result(
    workspace: &Workspace,
    context: &MutationContext,
    landed: LandedChange,
) -> Result<EditResult, WorkspaceError> {
    let (change, post) = record_change(workspace, &context.policy, landed)?;
    Ok(build_edit_result(
        context,
        vec![change],
        post.into_iter().collect(),
    ))
}

/// Marks the changed file and observes the lines that the result shows.
pub(crate) fn record_change(
    workspace: &Workspace,
    policy: &WorkspacePolicy,
    landed: LandedChange,
) -> Result<(FileChange, Option<PostEditSource>), WorkspaceError> {
    let path = landed.destination.as_ref().unwrap_or(&landed.path);
    let (file_generation, revision) = workspace.mark_file_changed(path)?;
    let post = landed
        .text
        .as_ref()
        .filter(|text| text.source.len() as u64 <= policy.max_observation_file_bytes)
        .map(|text| observe_new_text(workspace, policy, path, text, file_generation, &landed))
        .transpose()?;
    let observation = post.as_ref().map(|post| post.observation.clone());
    let after_sha256 = landed.text.map(|text| {
        observation.as_ref().map_or_else(
            || compute_sha256(text.source.as_bytes()),
            |receipt| receipt.content_sha256.clone(),
        )
    });
    let change = FileChange {
        path: landed.path,
        operation: landed.operation,
        destination: landed.destination,
        before_sha256: landed.before_sha256,
        after_sha256,
        observation,
        file_generation,
        revision,
        diff: landed.diff,
    };
    Ok((change, post))
}

fn observe_new_text(
    workspace: &Workspace,
    policy: &WorkspacePolicy,
    path: &str,
    text: &NormalizedText,
    generation: u64,
    landed: &LandedChange,
) -> Result<PostEditSource, WorkspaceError> {
    let total_lines = text.count_lines();
    let shown = landed.shown.unwrap_or(LineRange {
        start: 1,
        end: total_lines,
    });
    let budget = ReadBudget {
        bytes: policy.max_read_bytes,
        rendered: u64::MAX,
    };
    let lines = render_bounded(text, &[shown], budget);
    let complete_presentation = lines.len() == total_lines;
    let retention = get_retention(policy);
    let mut ledger = workspace.lock_observations()?;
    let observation = match landed.carried.as_deref() {
        Some((authorization, span)) => {
            let carried = (authorization, *span);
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

    Ok(PostEditSource {
        path: path.to_owned(),
        observation,
        lines,
        complete_presentation,
    })
}

fn build_edit_result(
    context: &MutationContext,
    changes: Vec<FileChange>,
    post_edit_sources: Vec<PostEditSource>,
) -> EditResult {
    EditResult {
        mode: context.mode.clone(),
        mode_generation: context.mode_generation,
        policy_generation: context.policy_generation,
        changes,
        post_edit_sources,
        preflight_complete: true,
        commit_complete: true,
        matching_strategy: None,
        confidence: None,
    }
}
