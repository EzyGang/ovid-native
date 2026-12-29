use std::fs;
use std::path::{Path, PathBuf};

use ovid_native_core::Workspace;

use crate::files::MutationContext;
use crate::files::patch::plan::PreparedOperation;
use crate::workspace::change::{LandedChange, commit_journaled, record_change};
use crate::workspace::{
    EditResult, WorkspaceError, compute_file_diff, create_file, move_file_noclobber,
    replace_path_atomically,
};

pub(super) fn commit_patch(
    workspace: &Workspace,
    prepared: Vec<PreparedOperation>,
    context: &MutationContext,
) -> Result<EditResult, WorkspaceError> {
    commit_journaled(
        workspace,
        context,
        prepared,
        PreparedOperation::build_journal_entry,
        |operation, _staging| commit_operation(workspace, operation, context),
    )
}

fn commit_operation(
    workspace: &Workspace,
    operation: PreparedOperation,
    context: &MutationContext,
) -> Result<LandedChange, WorkspaceError> {
    Ok(match operation {
        PreparedOperation::Create { path, text } => {
            let create_parents = context.edit_policy.create_parent_directories;
            create_file(workspace.root(), &path, &text.serialize(), create_parents)?;
            LandedChange {
                path,
                operation: "create",
                destination: None,
                before_sha256: None,
                shown: None,
                carried: None,
                diff: Some(compute_file_diff("", &text.source)),
                text: Some(text),
            }
        }
        PreparedOperation::Update {
            path,
            target,
            destination,
            before,
            text,
            bytes,
            shown,
            carried,
            diff,
        } => {
            replace_path_atomically(&target, &path, &before, &bytes)?;
            let updated = LandedChange {
                path,
                operation: "update",
                destination: None,
                before_sha256: Some(before),
                text: Some(text),
                shown: Some(shown),
                carried,
                diff: Some(diff),
            };
            // No cancellation stops the change between its two steps, because the new content is on the disk.
            match destination {
                Some(destination) => {
                    move_updated_file(workspace, context, &target, updated, destination)?
                }
                None => updated,
            }
        }
        PreparedOperation::Delete {
            path,
            target,
            before,
            diff,
        } => {
            fs::remove_file(&target)
                .map_err(|error| WorkspaceError::Write(format!("cannot delete {path}: {error}")))?;
            LandedChange {
                path,
                operation: "delete",
                destination: None,
                before_sha256: Some(before),
                text: None,
                shown: None,
                carried: None,
                diff: Some(diff),
            }
        }
    })
}

/// Moves a file whose new content is on the disk already, so a failed move still reports that change.
fn move_updated_file(
    workspace: &Workspace,
    context: &MutationContext,
    target: &Path,
    updated: LandedChange,
    (name, destination): (String, PathBuf),
) -> Result<LandedChange, WorkspaceError> {
    match move_file_noclobber(target, &destination, &updated.path, &name) {
        Ok(()) => Ok(LandedChange {
            operation: "move",
            destination: Some(name),
            ..updated
        }),
        Err(WorkspaceError::Write(_)) => {
            let path = updated.path.clone();
            let (change, _) = record_change(workspace, &context.policy, updated)?;
            Err(WorkspaceError::PartialCommit {
                landed: vec![path],
                pending: vec![name],
                changes: vec![change],
            })
        }
        Err(error) => Err(error),
    }
}
