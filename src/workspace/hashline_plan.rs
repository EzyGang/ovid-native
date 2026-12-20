use std::collections::{HashMap, HashSet};

use ovid_native_core::{Authorization, Workspace, compute_sha256, resolve_new_file};

use crate::files::MutationContext;
use crate::workspace::hashline_apply::apply_operations;
use crate::workspace::hashline_locator::resolve_operations;
use crate::workspace::hashline_rejection::{
    AnchorScope, RowScope, reject_empty_section, reject_unknown_tag,
};
use crate::workspace::hashline_types::{
    HashlineFilePlan, HashlinePlan, HashlineRegister, HashlineSection, PreparedHashlineSection,
    ResolvedHashlineOperation,
};
use crate::workspace::workflows::load_current;
use crate::workspace::{WorkspaceError, read_file_identity};

pub(crate) fn build_plan(
    workspace: &Workspace,
    sections: &[HashlineSection],
    context: &MutationContext,
    registers: &HashMap<String, HashlineRegister>,
) -> Result<HashlinePlan, WorkspaceError> {
    if sections.is_empty() {
        return Err(WorkspaceError::Patch(
            "Hashline patch must contain at least one file section".to_owned(),
        ));
    }
    if sections.len() > 64 {
        return Err(WorkspaceError::Limit(
            "Hashline patch exceeds the 64-path limit".to_owned(),
        ));
    }

    let mut seen_paths = HashSet::new();
    let mut prepared = Vec::new();
    for section in sections {
        context.ensure_active()?;
        let path = workspace.normalize_path(&section.path)?;
        if !seen_paths.insert(path.clone()) {
            return Err(WorkspaceError::Patch(format!(
                "duplicate Hashline file section: {}",
                section.path
            )));
        }
        prepared.push(prepare_section(workspace, section, &path, context)?);
    }
    for section in &prepared {
        let Some(destination) = section.file.destination.as_deref() else {
            continue;
        };
        if !seen_paths.insert(destination.to_owned()) {
            return Err(WorkspaceError::Patch(format!(
                "Hashline patch contains a conflicting path: {destination}"
            )));
        }
        resolve_new_file(workspace.root(), destination, false)?;
    }

    let mut named = registers.clone();
    let mut anonymous = None;
    for section in &mut prepared {
        apply_operations(section, &mut named, &mut anonymous)?;
    }

    Ok(HashlinePlan {
        files: prepared.into_iter().map(|section| section.file).collect(),
        named_registers: named,
    })
}

fn prepare_section(
    workspace: &Workspace,
    section: &HashlineSection,
    path: &str,
    context: &MutationContext,
) -> Result<PreparedHashlineSection, WorkspaceError> {
    let (target, current) =
        load_current(workspace, path, &context.policy).map_err(|error| match error {
            WorkspaceError::Read(_) => WorkspaceError::Patch(format!(
                "Hashline cannot edit a missing path; use write: {path}"
            )),
            other => other,
        })?;
    let (destination, remove) = read_file_directives(workspace, section, path)?;
    let whole_file = remove || destination.is_some();
    let rows = RowScope {
        workspace,
        policy: &context.policy,
        path,
        text: &current,
    };
    if section.operations.is_empty() {
        return Err(reject_empty_section(&rows));
    }
    let authorization = authorize_section(&rows, section, whole_file)?;
    let scope = AnchorScope {
        rows,
        authorization: &authorization,
    };
    let operations = resolve_editable_operations(&scope, section)?;

    Ok(PreparedHashlineSection {
        file: HashlineFilePlan {
            path: path.to_owned(),
            destination,
            remove,
            identity: Some(read_file_identity(&target, path)?),
            target,
            final_source: current.source.clone(),
            edit_span: None,
            authorization,
            current,
        },
        operations,
    })
}

fn read_file_directives(
    workspace: &Workspace,
    section: &HashlineSection,
    path: &str,
) -> Result<(Option<String>, bool), WorkspaceError> {
    let directives = section
        .operations
        .iter()
        .filter(|operation| matches!(operation.kind.as_str(), "remove" | "move"))
        .collect::<Vec<_>>();
    if directives.len() > 1 {
        return Err(WorkspaceError::Patch(format!(
            "Hashline section has incompatible file directives: {path}"
        )));
    }
    if directives
        .first()
        .is_some_and(|operation| operation.kind == "move" && operation.destination.is_none())
    {
        return Err(WorkspaceError::Patch(format!(
            "Hashline move is missing its destination: {path}"
        )));
    }
    let destination = directives
        .first()
        .and_then(|operation| operation.destination.as_deref())
        .map(|destination| workspace.normalize_path(destination))
        .transpose()?;
    let remove = directives
        .first()
        .is_some_and(|operation| operation.kind == "remove");
    Ok((destination, remove))
}

fn authorize_section(
    scope: &RowScope<'_>,
    section: &HashlineSection,
    whole_file: bool,
) -> Result<Authorization, WorkspaceError> {
    if whole_file {
        let digest = compute_sha256(scope.text.source.as_bytes());
        let authorization =
            scope
                .workspace
                .lock_observations()?
                .resolve(scope.path, &section.tag, &digest)?;
        authorization.require_complete(scope.path)?;
        return Ok(authorization);
    }

    let resolved = scope
        .workspace
        .lock_observations()?
        .resolve_tag(scope.path, &section.tag);
    match resolved {
        Err(ovid_native_core::WorkspaceError::ObservationNotFound(message)) => {
            Err(reject_unknown_tag(
                scope,
                WorkspaceError::ObservationNotFound(message),
                &section.operations,
            ))
        }
        other => Ok(other?),
    }
}

fn resolve_editable_operations(
    scope: &AnchorScope<'_>,
    section: &HashlineSection,
) -> Result<Vec<ResolvedHashlineOperation>, WorkspaceError> {
    let editable = section
        .operations
        .iter()
        .filter(|operation| !matches!(operation.kind.as_str(), "remove" | "move"))
        .cloned()
        .collect::<Vec<_>>();
    resolve_operations(scope, &editable)
}
