use std::fs;

use ovid_native_core::{Workspace, compute_sha256};

use crate::files::MutationContext;
use crate::workspace::journal::{MutationJournal, begin_mutation, finish_mutation, mark_landed};
use crate::workspace::patch_plan::PreparedOperation;
use crate::workspace::workflows::{build_edit_result, record_edit};
use crate::workspace::{
    EditResult, FileChange, PostEditSource, WorkspaceError, compute_file_diff, create_file,
    move_file_noclobber, replace_path_atomically,
};

pub(super) fn commit_patch(
    workspace: &Workspace,
    prepared: Vec<PreparedOperation>,
    context: &MutationContext,
) -> Result<EditResult, WorkspaceError> {
    let journal = begin_mutation(
        workspace,
        prepared.iter().map(PreparedOperation::build_journal_entry),
    )?;
    let committed = commit_patch_operations(workspace, prepared, context, journal.as_ref());
    finish_mutation(journal, committed)
}

fn commit_patch_operations(
    workspace: &Workspace,
    prepared: Vec<PreparedOperation>,
    context: &MutationContext,
    journal: Option<&MutationJournal>,
) -> Result<EditResult, WorkspaceError> {
    let pending = prepared
        .iter()
        .map(PreparedOperation::summarize)
        .collect::<Vec<_>>();
    let mut landed = Vec::new();
    let mut changes = Vec::with_capacity(prepared.len());
    let mut post_edit_sources = Vec::new();
    for (index, operation) in prepared.into_iter().enumerate() {
        let result = commit_patch_operation(
            workspace,
            operation,
            context,
            &mut changes,
            &mut post_edit_sources,
        );
        match result {
            Ok(summary) => {
                landed.push(summary);
                mark_landed(journal, index);
            }
            Err(WorkspaceError::PartialCommit {
                landed: operation_landed,
                pending: operation_pending,
                ..
            }) => {
                landed.extend(operation_landed);
                let mut remaining = operation_pending;
                remaining.extend_from_slice(&pending[index + 1..]);
                return Err(WorkspaceError::PartialCommit {
                    landed,
                    pending: remaining,
                    changes,
                });
            }
            Err(error) if landed.is_empty() => return Err(error),
            Err(_) => {
                return Err(WorkspaceError::PartialCommit {
                    landed,
                    pending: pending[index..].to_vec(),
                    changes,
                });
            }
        }
    }

    Ok(build_edit_result(
        context,
        changes,
        post_edit_sources,
        None,
        None,
    ))
}

fn commit_patch_operation(
    workspace: &Workspace,
    operation: PreparedOperation,
    context: &MutationContext,
    changes: &mut Vec<FileChange>,
    post_edit_sources: &mut Vec<PostEditSource>,
) -> Result<String, WorkspaceError> {
    context.ensure_active()?;

    match operation {
        PreparedOperation::Create { path, text } => {
            let create_parents = context.edit_policy.create_parent_directories;
            context.ensure_active()?;
            create_file(workspace.root(), &path, &text.serialize(), create_parents)?;
            let after = compute_sha256(text.source.as_bytes());
            let diff = compute_file_diff("", &text.source);
            let (change, post) = record_edit(workspace, &path, &text, None, None, &context.policy)?
                .into_change(path.clone(), "create", None, None, after, Some(diff));
            post_edit_sources.extend(post);
            changes.push(change);
            Ok(path)
        }
        PreparedOperation::Update {
            path,
            target,
            destination,
            before,
            text,
            bytes,
            changed,
            carried,
            diff,
        } => {
            context.ensure_active()?;
            replace_path_atomically(&target, &path, &before, &bytes)?;
            let (result_path, operation, destination_name) = match destination {
                Some((name, destination_target)) => {
                    context.ensure_active()?;
                    move_file_noclobber(&target, &destination_target, &path, &name)?;
                    (name.clone(), "move", Some(name))
                }
                None => (path.clone(), "update", None),
            };
            let after = compute_sha256(text.source.as_bytes());
            let carried = carried
                .as_deref()
                .map(|(authorization, span)| (authorization, *span));
            let (change, post) = record_edit(
                workspace,
                &result_path,
                &text,
                changed,
                carried,
                &context.policy,
            )?
            .into_change(
                path.clone(),
                operation,
                destination_name,
                Some(before),
                after,
                Some(diff),
            );
            post_edit_sources.extend(post);
            changes.push(change);
            Ok(path)
        }
        PreparedOperation::Delete {
            path,
            target,
            before,
            diff,
        } => {
            context.ensure_active()?;
            fs::remove_file(&target)
                .map_err(|error| WorkspaceError::Write(format!("cannot delete {path}: {error}")))?;
            let (file_generation, revision) = workspace.mark_file_changed(&path)?;
            changes.push(FileChange {
                path: path.clone(),
                operation: "delete".to_owned(),
                destination: None,
                before_sha256: Some(before),
                after_sha256: None,
                observation: None,
                file_generation,
                revision,
                diff: Some(diff),
            });
            Ok(path)
        }
    }
}
