use std::{
    collections::HashSet,
    path::{Path, PathBuf},
};

use ovid_native_core::{
    Authorization, EditSpan, LineRange, NormalizedText, Workspace, compute_sha256, resolve_new_file,
};

use crate::files::MutationContext;
use crate::workspace::journal::JournalEntry;
use crate::workspace::patch::{PatchOperation, PatchOperationKind};
use crate::workspace::unified_diff::apply_unified_diff;
use crate::workspace::workflows::{find_edit_span, load_complete_file, load_current};
use crate::workspace::{FileDiff, WorkspaceError, compute_file_diff};

#[derive(Debug)]
pub(super) enum PreparedOperation {
    Create {
        path: String,
        text: NormalizedText,
    },
    Update {
        path: String,
        target: PathBuf,
        destination: Option<(String, PathBuf)>,
        before: String,
        text: NormalizedText,
        bytes: Vec<u8>,
        changed: Option<LineRange>,
        carried: Option<Box<(Authorization, EditSpan)>>,
        diff: FileDiff,
    },
    Delete {
        path: String,
        target: PathBuf,
        before: String,
        diff: FileDiff,
    },
}

impl PreparedOperation {
    pub(super) fn summarize(&self) -> String {
        match self {
            Self::Create { path, .. } | Self::Update { path, .. } | Self::Delete { path, .. } => {
                path.clone()
            }
        }
    }

    pub(super) fn build_journal_entry(&self) -> (JournalEntry, Option<&Path>) {
        match self {
            Self::Create { path, text } => (
                JournalEntry::new(
                    "create",
                    path,
                    None,
                    None,
                    Some(compute_sha256(text.source.as_bytes())),
                ),
                None,
            ),
            Self::Update {
                path,
                target,
                destination,
                before,
                text,
                ..
            } => (
                JournalEntry::new(
                    if destination.is_some() {
                        "move"
                    } else {
                        "update"
                    },
                    path,
                    destination.as_ref().map(|(name, _)| name.clone()),
                    Some(before.clone()),
                    Some(compute_sha256(text.source.as_bytes())),
                ),
                Some(target),
            ),
            Self::Delete {
                path,
                target,
                before,
                ..
            } => (
                JournalEntry::new("delete", path, None, Some(before.clone()), None),
                Some(target),
            ),
        }
    }
}

pub(super) fn preflight_patch(
    workspace: &Workspace,
    operations: &[PatchOperation],
    context: &MutationContext,
) -> Result<Vec<PreparedOperation>, WorkspaceError> {
    let mut prepared = Vec::with_capacity(operations.len());
    let mut paths = HashSet::new();
    for operation in operations {
        if !paths.insert(operation.path.clone()) {
            return Err(WorkspaceError::Patch(format!(
                "workspace patch contains duplicate source path: {}",
                operation.path
            )));
        }
        if operation.kind != PatchOperationKind::Update && operation.destination.is_some() {
            return Err(WorkspaceError::Patch(format!(
                "only update patches accept a destination: {}",
                operation.path
            )));
        }
        prepared.push(match operation.kind {
            PatchOperationKind::Create => operation.prepare_create(workspace, context)?,
            PatchOperationKind::Update => {
                operation.prepare_update(workspace, context, &mut paths)?
            }
            PatchOperationKind::Delete => operation.prepare_delete(workspace, context)?,
        });
    }
    Ok(prepared)
}

impl PatchOperation {
    fn prepare_create(
        &self,
        workspace: &Workspace,
        context: &MutationContext,
    ) -> Result<PreparedOperation, WorkspaceError> {
        let body = self.body.as_deref().ok_or_else(|| {
            WorkspaceError::Patch(format!("create patch has no content: {}", self.path))
        })?;
        let text = NormalizedText::from_replacement(body);
        let create_parents = context.edit_policy.create_parent_directories;
        resolve_new_file(workspace.root(), &self.path, create_parents).map(drop)?;
        Ok(PreparedOperation::Create {
            path: self.path.clone(),
            text,
        })
    }

    fn prepare_update(
        &self,
        workspace: &Workspace,
        context: &MutationContext,
        paths: &mut HashSet<String>,
    ) -> Result<PreparedOperation, WorkspaceError> {
        let body = self.body.as_deref().ok_or_else(|| {
            WorkspaceError::Patch(format!("update patch has no diff: {}", self.path))
        })?;
        let (target, current) = load_current(workspace, &self.path, &context.policy)?;
        let before = compute_sha256(current.source.as_bytes());
        let authorization = workspace
            .lock_observations()?
            .authorize_current(&self.path, &before)?;
        if self.destination.is_some() {
            authorization.require_complete(&self.path)?;
        }
        let (source, required, changed) = apply_unified_diff(
            &current,
            body,
            context.edit_policy.allow_fuzzy_replace,
            context.edit_policy.fuzzy_replace_threshold,
        )?;
        authorization.require_lines(&self.path, &current, &required)?;
        let text = NormalizedText::from_replacement(&source);
        let bytes = current.serialize_with_current(&text.source);
        let destination = self
            .destination
            .as_deref()
            .map(|path| {
                if !paths.insert(path.to_owned()) {
                    return Err(WorkspaceError::Patch(format!(
                        "workspace patch contains a duplicate path: {path}"
                    )));
                }
                Ok((
                    path.to_owned(),
                    resolve_new_file(workspace.root(), path, false)?,
                ))
            })
            .transpose()?;
        let carried = find_edit_span(&current.source, &text.source)
            .map(|span| Box::new((authorization, span)));
        let diff = compute_file_diff(&current.source, &text.source);
        Ok(PreparedOperation::Update {
            path: self.path.clone(),
            target,
            destination,
            before,
            text,
            bytes,
            changed,
            carried,
            diff,
        })
    }

    fn prepare_delete(
        &self,
        workspace: &Workspace,
        context: &MutationContext,
    ) -> Result<PreparedOperation, WorkspaceError> {
        if self.body.is_some() || self.destination.is_some() {
            return Err(WorkspaceError::Patch(format!(
                "delete patch cannot contain content or destination: {}",
                self.path
            )));
        }
        let (target, current, before) = load_complete_file(workspace, &self.path, &context.policy)?;
        Ok(PreparedOperation::Delete {
            path: self.path.clone(),
            target,
            before,
            diff: compute_file_diff(&current.source, ""),
        })
    }
}
