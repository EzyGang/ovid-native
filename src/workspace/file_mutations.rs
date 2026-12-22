use std::fs;

use ovid_native_core::{NormalizedText, Workspace, compute_sha256, resolve_new_file};

use crate::files::MutationContext;
use crate::workspace::workflows::{
    build_edit_result, load_complete_file, load_current, record_edit,
};
use crate::workspace::{
    EditResult, FileChange, PostEditSource, WorkspaceError, create_file, move_file_noclobber,
    replace_path_atomically,
};

pub(crate) fn create_text_file(
    workspace: &Workspace,
    path: &str,
    content: &str,
    context: &MutationContext,
) -> Result<EditResult, WorkspaceError> {
    context.ensure_active()?;

    let path = workspace.normalize_path(path)?;
    let _coordinator = workspace.acquire_write_guard()?;
    let text = NormalizedText::from_replacement(content);
    let create_parents = context.edit_policy.create_parent_directories;
    let is_only_parent_missing = !create_parents
        && resolve_new_file(workspace.root(), &path, false).is_err()
        && resolve_new_file(workspace.root(), &path, true).is_ok();
    if is_only_parent_missing {
        return Err(WorkspaceError::Write(format!(
            "The workspace policy does not allow parent folder creation: {path}. Create the \
             parent folder first, for example with bash `mkdir -p`. Then write the file again."
        )));
    }
    context.ensure_active()?;
    create_file(workspace.root(), &path, &text.serialize(), create_parents)
        .map_err(|error| reject_existing_file(workspace, &path, context, error))?;
    let after = compute_sha256(text.source.as_bytes());
    let change = record_edit(workspace, &path, &text, None, None, &context.policy)?
        .into_change(path, "create", None, None, after);
    Ok(build_single_change_result(context, change))
}

fn reject_existing_file(
    workspace: &Workspace,
    path: &str,
    context: &MutationContext,
    error: WorkspaceError,
) -> WorkspaceError {
    let exists = fs::symlink_metadata(workspace.root().join(path)).is_ok();
    if !exists || !matches!(error, WorkspaceError::Write(_)) {
        return error;
    }

    let tag = load_current(workspace, path, &context.policy)
        .ok()
        .and_then(|(_, current)| {
            let digest = compute_sha256(current.source.as_bytes());
            let mut ledger = workspace.lock_observations().ok()?;
            let receipt = ledger.authorize_current(path, &digest).ok()?.receipt;
            receipt.complete_presentation.then_some(receipt.tag)
        });
    WorkspaceError::Write(match tag {
        Some(tag) => format!(
            "{path} already exists. To overwrite it, send write with operation replace and \
             tag {tag}. To change part of it, use edit."
        ),
        None => format!(
            "{path} already exists. To overwrite it, read {path} without a line range. Then send \
             write with operation replace and the tag of its [{path}#TAG] header as tag. To \
             change part of it, use edit."
        ),
    })
}

pub(crate) fn replace_text_file(
    workspace: &Workspace,
    path: &str,
    content: &str,
    tag: &str,
    context: &MutationContext,
) -> Result<EditResult, WorkspaceError> {
    let path = workspace.normalize_path(path)?;
    let _coordinator = workspace.acquire_write_guard()?;
    context.ensure_active()?;

    let (target, current) = load_current(workspace, &path, &context.policy)?;
    let before = compute_sha256(current.source.as_bytes());
    let tag = tag.to_ascii_uppercase();
    let resolved = workspace.lock_observations()?.resolve(&path, &tag, &before);
    let authorization = resolved.map_err(|error| match error {
        ovid_native_core::WorkspaceError::ObservationNotFound(_) => WorkspaceError::ObservationNotFound(format!(
            "no read in this session gave {path}#{tag}. Read {path} without a line range and use the tag of its \
             [{path}#TAG] header"
        )),
        other => other.into(),
    })?;
    if !authorization.receipt.complete_presentation {
        let visible = &authorization.receipt.visible_ranges;
        let ranges = visible.iter().map(ToString::to_string).collect::<Vec<_>>();
        return Err(WorkspaceError::UnseenLine(format!(
            "replace needs a read of all of {path}. Tag #{tag} covers lines {} only. Read {path} without a range, \
             or use edit",
            ranges.join(", ")
        )));
    }
    let replacement = NormalizedText::from_replacement(content);
    context.ensure_active()?;
    replace_path_atomically(&target, &path, &before, &replacement.serialize())?;
    let after = compute_sha256(replacement.source.as_bytes());
    let edited = record_edit(workspace, &path, &replacement, None, None, &context.policy)?;
    let change = edited.into_change(path, "update", None, Some(before), after);
    Ok(build_single_change_result(context, change))
}

pub(crate) fn delete_text_file(
    workspace: &Workspace,
    path: &str,
    context: &MutationContext,
) -> Result<EditResult, WorkspaceError> {
    let path = workspace.normalize_path(path)?;
    let _coordinator = workspace.acquire_write_guard()?;
    context.ensure_active()?;

    let (target, _, before) = load_complete_file(workspace, &path, &context.policy)?;
    context.ensure_active()?;
    fs::remove_file(&target)
        .map_err(|error| WorkspaceError::Write(format!("cannot delete {path}: {error}")))?;
    let (file_generation, revision) = workspace.mark_file_changed(&path)?;

    Ok(build_edit_result(
        context,
        vec![FileChange {
            path: path.clone(),
            operation: "delete".to_owned(),
            destination: None,
            before_sha256: Some(before),
            after_sha256: None,
            observation: None,
            file_generation,
            revision,
        }],
        Vec::new(),
        None,
        None,
    ))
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
    context.ensure_active()?;
    let destination_path = resolve_new_file(workspace.root(), &destination, false)?;
    context.ensure_active()?;
    move_file_noclobber(&target, &destination_path, &path, &destination)?;
    let change = record_edit(
        workspace,
        &destination,
        &current,
        None,
        None,
        &context.policy,
    )?
    .into_change(
        path,
        "move",
        Some(destination),
        Some(before.clone()),
        before,
    );
    Ok(build_single_change_result(context, change))
}

fn build_single_change_result(
    context: &MutationContext,
    (change, post): (FileChange, Option<PostEditSource>),
) -> EditResult {
    build_edit_result(
        context,
        vec![change],
        post.into_iter().collect(),
        None,
        None,
    )
}
