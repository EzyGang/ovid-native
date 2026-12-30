use std::fs;

use ovid_native_core::{
    NormalizedText, Workspace, compute_sha256, resolve_contained_file, resolve_new_file,
};

use crate::files::MutationContext;
use crate::files::line_endings::LineEndings;
use crate::workspace::change::{LandedChange, build_edit_result, record_change};
use crate::workspace::workflows::{load_complete_file, load_current};
use crate::workspace::{
    EditResult, FileDiff, WorkspaceError, compute_file_diff, create_file, move_file_noclobber,
    overwrite_path_atomically,
};

pub(crate) fn write_text_file(
    workspace: &Workspace,
    path: &str,
    content: &str,
    context: &MutationContext,
) -> Result<EditResult, WorkspaceError> {
    context.ensure_active()?;

    let path = workspace.normalize_path(path)?;
    let _coordinator = workspace.acquire_write_guard()?;
    let mut text = NormalizedText::from_replacement(content);
    let exists = fs::symlink_metadata(workspace.root().join(&path)).is_ok();
    let (operation, before_sha256, diff) = if exists {
        let (before, diff) = overwrite_existing_file(workspace, &path, &mut text, context)?.unzip();
        ("update", before, diff)
    } else {
        create_missing_file(workspace, &path, &text, context)?;
        ("create", None, Some(compute_file_diff("", &text.source)))
    };
    build_single_change_result(
        workspace,
        context,
        LandedChange {
            path,
            operation,
            destination: None,
            before_sha256,
            text: Some(text),
            shown: None,
            carried: None,
            diff,
        },
    )
}

pub(crate) fn delete_text_file(
    workspace: &Workspace,
    path: &str,
    context: &MutationContext,
) -> Result<EditResult, WorkspaceError> {
    let path = workspace.normalize_path(path)?;
    let _coordinator = workspace.acquire_write_guard()?;
    context.ensure_active()?;

    let (target, current, before) = load_complete_file(workspace, &path, &context.policy)?;
    fs::remove_file(&target)
        .map_err(|error| WorkspaceError::Write(format!("cannot delete {path}: {error}")))?;
    build_single_change_result(
        workspace,
        context,
        LandedChange {
            path,
            operation: "delete",
            destination: None,
            before_sha256: Some(before),
            text: None,
            shown: None,
            carried: None,
            diff: Some(compute_file_diff(&current.source, "")),
        },
    )
}

pub(crate) fn move_text_file(
    workspace: &Workspace,
    path: &str,
    destination: &str,
    context: &MutationContext,
) -> Result<EditResult, WorkspaceError> {
    let path = workspace.normalize_path(path)?;
    let destination = workspace.normalize_path(destination)?;
    let _coordinator = workspace.acquire_write_guard()?;
    let (target, current, before) = load_complete_file(workspace, &path, &context.policy)?;
    let destination_path = resolve_new_file(workspace.root(), &destination, false)?;
    context.ensure_active()?;
    move_file_noclobber(&target, &destination_path, &path, &destination)?;
    build_single_change_result(
        workspace,
        context,
        LandedChange {
            path,
            operation: "move",
            destination: Some(destination),
            before_sha256: Some(before),
            text: Some(current),
            shown: None,
            carried: None,
            diff: Some(FileDiff::default()),
        },
    )
}

fn overwrite_existing_file(
    workspace: &Workspace,
    path: &str,
    text: &mut NormalizedText,
    context: &MutationContext,
) -> Result<Option<(String, FileDiff)>, WorkspaceError> {
    let target = resolve_contained_file(workspace.root(), path)?;
    let (before, bytes) = match load_current(workspace, path, &context.policy) {
        Ok((_, current)) => {
            // A file without a line break has no line ending to keep.
            let bytes = if current.source.contains('\n') {
                let mut endings = LineEndings::new(&current);
                endings.replace_text(0, &current.source, &text.source);
                endings.serialize(&text.source)
            } else {
                text.serialization.bom = current.serialization.bom;
                text.serialize()
            };
            let diff = compute_file_diff(&current.source, &text.source);
            let before = compute_sha256(current.source.as_bytes());
            (Some((before, diff)), bytes)
        }
        Err(WorkspaceError::Binary(_) | WorkspaceError::Encoding(_) | WorkspaceError::Limit(_)) => {
            (None, text.serialize())
        }
        Err(error) => return Err(error),
    };
    context.ensure_active()?;
    overwrite_path_atomically(&target, path, &bytes)?;
    Ok(before)
}

fn create_missing_file(
    workspace: &Workspace,
    path: &str,
    text: &NormalizedText,
    context: &MutationContext,
) -> Result<(), WorkspaceError> {
    let create_parents = context.edit_policy.create_parent_directories;
    let is_only_parent_missing = !create_parents
        && resolve_new_file(workspace.root(), path, false).is_err()
        && resolve_new_file(workspace.root(), path, true).is_ok();
    if is_only_parent_missing {
        return Err(WorkspaceError::Write(format!(
            "The workspace policy does not allow parent folder creation: {path}. Create the \
             parent folder first, for example with bash `mkdir -p`. Then write the file again."
        )));
    }
    context.ensure_active()?;
    create_file(workspace.root(), path, &text.serialize(), create_parents)
}

fn build_single_change_result(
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
