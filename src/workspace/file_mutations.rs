use std::fs;

use ovid_native_core::{
    NormalizedText, Workspace, compute_sha256, resolve_contained_file, resolve_new_file,
};

use crate::files::MutationContext;
use crate::workspace::workflows::{
    build_edit_result, load_complete_file, load_current, record_edit,
};
use crate::workspace::{
    EditResult, FileChange, FileDiff, PostEditSource, WorkspaceError, compute_file_diff,
    create_file, move_file_noclobber, overwrite_path_atomically,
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
    let (operation, before, diff) = if exists {
        let (before, diff) = overwrite_existing_file(workspace, &path, &mut text, context)?.unzip();
        ("update", before, diff)
    } else {
        create_missing_file(workspace, &path, &text, context)?;
        ("create", None, Some(compute_file_diff("", &text.source)))
    };
    let after = compute_sha256(text.source.as_bytes());
    let change = record_edit(workspace, &path, &text, None, None, &context.policy)?
        .into_change(path, operation, None, before, after, diff);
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

    let (target, current, before) = load_complete_file(workspace, &path, &context.policy)?;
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
            diff: Some(compute_file_diff(&current.source, "")),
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
        Some(FileDiff::default()),
    );
    Ok(build_single_change_result(context, change))
}

fn overwrite_existing_file(
    workspace: &Workspace,
    path: &str,
    text: &mut NormalizedText,
    context: &MutationContext,
) -> Result<Option<(String, FileDiff)>, WorkspaceError> {
    let target = resolve_contained_file(workspace.root(), path)?;
    let before = match load_current(workspace, path, &context.policy) {
        Ok((_, current)) => {
            text.serialization.bom = current.serialization.bom;
            // A file without a line break has no line ending to keep.
            if current.source.contains('\n') {
                text.serialization.line_ending = current.serialization.line_ending;
            }
            let diff = compute_file_diff(&current.source, &text.source);
            Some((compute_sha256(current.source.as_bytes()), diff))
        }
        Err(WorkspaceError::Binary(_) | WorkspaceError::Encoding(_) | WorkspaceError::Limit(_)) => {
            None
        }
        Err(error) => return Err(error),
    };
    context.ensure_active()?;
    overwrite_path_atomically(&target, path, &text.serialize())?;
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
    create_file(workspace.root(), path, &text.serialize(), create_parents).map(drop)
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
