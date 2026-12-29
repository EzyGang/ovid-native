use std::collections::HashSet;
use std::path::PathBuf;

use ovid_native_core::{
    Authorization, NormalizedText, Workspace, WorkspaceError as CoreError, compute_sha256,
    resolve_new_file,
};

use crate::files::MutationContext;
use crate::workspace::hashline_apply::apply_edits;
use crate::workspace::hashline_locator::resolve_operations;
use crate::workspace::hashline_rejection::{
    AnchorScope, RowScope, reject_empty_section, reject_unknown_tag,
};
use crate::workspace::hashline_types::{
    HashlineEffect, HashlineFilePlan, HashlineOperation, HashlineRegisters, HashlineSection,
    ResolvedEdit,
};
use crate::workspace::workflows::{carry_observation, load_current};
use crate::workspace::{FileIdentity, WorkspaceError, compute_file_diff, read_file_identity};

const MAX_SECTIONS: usize = 64;

/// A section whose statements are resolved and checked against the current file.
struct PreparedSection {
    path: String,
    target: PathBuf,
    identity: FileIdentity,
    current: NormalizedText,
    authorization: Authorization,
    effect: HashlineEffect,
    edits: Vec<ResolvedEdit>,
}

/// Plans the change of each file. The plan of all files is complete before the first write.
pub(crate) fn build_plan(
    workspace: &Workspace,
    sections: &[HashlineSection],
    context: &MutationContext,
    registers: &mut HashlineRegisters,
) -> Result<Vec<HashlineFilePlan>, WorkspaceError> {
    if sections.is_empty() {
        return Err(WorkspaceError::Patch(
            "Hashline patch must contain at least one file section".to_owned(),
        ));
    }
    if sections.len() > MAX_SECTIONS {
        return Err(WorkspaceError::Limit(format!(
            "Hashline patch exceeds the {MAX_SECTIONS}-path limit"
        )));
    }

    let mut paths = HashSet::new();
    let mut prepared = Vec::with_capacity(sections.len());
    for section in sections {
        context.ensure_active()?;
        let path = workspace.normalize_path(&section.path)?;
        if !paths.insert(path.clone()) {
            return Err(WorkspaceError::Patch(format!(
                "duplicate Hashline file section: {}",
                section.path
            )));
        }
        prepared.push(prepare_section(workspace, section, path, context)?);
    }
    for section in &prepared {
        let HashlineEffect::Move(destination) = &section.effect else {
            continue;
        };
        if !paths.insert(destination.clone()) {
            return Err(WorkspaceError::Patch(format!(
                "Hashline patch contains a conflicting path: {destination}"
            )));
        }
        resolve_new_file(workspace.root(), destination, false)?;
    }

    prepared
        .into_iter()
        .map(|section| plan_file(section, registers))
        .collect()
}

fn prepare_section(
    workspace: &Workspace,
    section: &HashlineSection,
    path: String,
    context: &MutationContext,
) -> Result<PreparedSection, WorkspaceError> {
    let (target, current) =
        load_current(workspace, &path, &context.policy).map_err(|error| match error {
            WorkspaceError::Read(_) => WorkspaceError::Patch(format!(
                "Hashline cannot edit a missing path; use write: {path}"
            )),
            other => other,
        })?;
    let (directives, operations): (Vec<_>, Vec<_>) = section
        .operations
        .iter()
        .partition(|operation| matches!(operation.kind.as_str(), "remove" | "move"));
    let effect = read_directives(workspace, &directives, &path)?;
    let rows = RowScope {
        workspace,
        policy: &context.policy,
        path: &path,
        text: &current,
    };
    if section.operations.is_empty() {
        return Err(reject_empty_section(&rows));
    }
    let authorization = match effect {
        HashlineEffect::Update => authorize_edit(&rows, &section.tag, &operations)?,
        HashlineEffect::Delete | HashlineEffect::Move(_) => authorize_file(&rows, &section.tag)?,
    };
    let edits = resolve_operations(
        &AnchorScope {
            rows,
            authorization: &authorization,
        },
        &operations,
    )?;

    Ok(PreparedSection {
        identity: read_file_identity(&target, &path)?,
        path,
        target,
        current,
        authorization,
        effect,
        edits,
    })
}

fn read_directives(
    workspace: &Workspace,
    directives: &[&HashlineOperation],
    path: &str,
) -> Result<HashlineEffect, WorkspaceError> {
    let directive = match directives {
        [] => return Ok(HashlineEffect::Update),
        [directive] => directive,
        _ => {
            return Err(WorkspaceError::Patch(format!(
                "Hashline section has incompatible file directives: {path}"
            )));
        }
    };
    if directive.kind == "remove" {
        return Ok(HashlineEffect::Delete);
    }
    let destination = directive.destination.as_deref().ok_or_else(|| {
        WorkspaceError::Patch(format!("Hashline move is missing its destination: {path}"))
    })?;
    Ok(HashlineEffect::Move(workspace.normalize_path(destination)?))
}

/// An edit can use the tag of older content, because each anchor then proves its line.
fn authorize_edit(
    rows: &RowScope<'_>,
    tag: &str,
    operations: &[&HashlineOperation],
) -> Result<Authorization, WorkspaceError> {
    let resolved = rows
        .workspace
        .lock_observations()?
        .resolve_tag(rows.path, tag);
    resolved.map_err(|error| match error {
        CoreError::ObservationNotFound(_) => reject_unknown_tag(rows, error.into(), operations),
        other => other.into(),
    })
}

/// A delete or a move needs the tag of the current content and an observation of each line.
fn authorize_file(rows: &RowScope<'_>, tag: &str) -> Result<Authorization, WorkspaceError> {
    let digest = compute_sha256(rows.text.source.as_bytes());
    let authorization = rows
        .workspace
        .lock_observations()?
        .resolve(rows.path, tag, &digest)?;
    authorization.require_complete(rows.path)?;
    Ok(authorization)
}

fn plan_file(
    section: PreparedSection,
    registers: &mut HashlineRegisters,
) -> Result<HashlineFilePlan, WorkspaceError> {
    let current = section.current;
    let edited = apply_edits(&current, &section.edits, registers)?;
    let is_deleted = section.effect == HashlineEffect::Delete;
    let bytes =
        (!is_deleted && edited != current.source).then(|| current.serialize_with_current(&edited));
    let before = compute_sha256(current.source.as_bytes());
    let diff = compute_file_diff(&current.source, if is_deleted { "" } else { &edited });
    let carried = carry_observation(section.authorization, &current.source, &edited);
    let text = match &bytes {
        Some(bytes) => NormalizedText::decode(bytes.clone())?,
        None => current,
    };

    Ok(HashlineFilePlan {
        path: section.path,
        target: section.target,
        identity: section.identity,
        before,
        effect: section.effect,
        bytes,
        text: (!is_deleted).then_some(text),
        carried,
        diff,
    })
}
