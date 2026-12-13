use std::fs;

use ovid_native_core::{
    NormalizedText, Workspace, compute_sha256, normalize_relative, resolve_new_file,
};

use crate::files::MutationContext;
use crate::workspace::workflows::{
    build_edit_result, load_complete_file, load_current, record_edit,
};
use crate::workspace::{
    EditResult, FileChange, WorkspaceError, create_file, move_file_noclobber,
    replace_path_atomically,
};

pub(crate) fn create_text_file(
    workspace: &Workspace,
    path: &str,
    content: &str,
    create_parents: bool,
    context: &MutationContext,
) -> Result<EditResult, WorkspaceError> {
    context.ensure_active()?;

    let path = normalize_relative(path)?;
    let _coordinator = workspace.acquire_write_guard()?;
    let text = NormalizedText::from_replacement(content);
    let parents_allowed = create_parents && context.edit_policy.create_parent_directories;
    if create_parents && !parents_allowed {
        return Err(WorkspaceError::Write(format!(
            "workspace policy does not allow parent creation: {path}"
        )));
    }
    context.ensure_active()?;
    create_file(workspace.root(), &path, &text.serialize(), parents_allowed)?;
    let after = compute_sha256(text.source.as_bytes());
    let (change, post) = record_edit(workspace, &path, &text, None, &context.policy)?
        .into_change(path, "create", None, None, after);

    Ok(build_edit_result(
        context,
        vec![change],
        post.into_iter().collect(),
        None,
        None,
    ))
}

pub(crate) fn replace_text_file(
    workspace: &Workspace,
    path: &str,
    content: &str,
    expected_observation: &str,
    context: &MutationContext,
) -> Result<EditResult, WorkspaceError> {
    let path = normalize_relative(path)?;
    let _coordinator = workspace.acquire_write_guard()?;
    context.ensure_active()?;

    let (target, current) = load_current(workspace, &path, &context.policy)?;
    let before = compute_sha256(current.source.as_bytes());
    let authorization =
        workspace
            .lock_observations()?
            .resolve(&path, expected_observation, &before)?;
    authorization.require_complete(&path)?;
    let replacement = NormalizedText::from_replacement(content);
    context.ensure_active()?;
    replace_path_atomically(&target, &path, &before, &replacement.serialize())?;
    let after = compute_sha256(replacement.source.as_bytes());
    let (change, post) = record_edit(workspace, &path, &replacement, None, &context.policy)?
        .into_change(path, "update", None, Some(before), after);

    Ok(build_edit_result(
        context,
        vec![change],
        post.into_iter().collect(),
        None,
        None,
    ))
}

pub(crate) fn delete_text_file(
    workspace: &Workspace,
    path: &str,
    context: &MutationContext,
) -> Result<EditResult, WorkspaceError> {
    let path = normalize_relative(path)?;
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
    let path = normalize_relative(path)?;
    let destination = normalize_relative(destination)?;
    let _coordinator = workspace.acquire_write_guard()?;
    let (target, current, before) = load_complete_file(workspace, &path, &context.policy)?;
    context.ensure_active()?;
    let destination_path = resolve_new_file(workspace.root(), &destination, false)?;
    context.ensure_active()?;
    move_file_noclobber(&target, &destination_path, &path, &destination)?;
    let (change, post) = record_edit(workspace, &destination, &current, None, &context.policy)?
        .into_change(
            path,
            "move",
            Some(destination),
            Some(before.clone()),
            before,
        );

    Ok(build_edit_result(
        context,
        vec![change],
        post.into_iter().collect(),
        None,
        None,
    ))
}
