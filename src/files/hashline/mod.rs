mod apply;
mod block;
mod locator;
mod plan;
mod rejection;
pub(in crate::files) mod stage;
pub(crate) mod types;

use std::collections::HashMap;
use std::path::Path;

use ovid_native_core::{LineRange, Workspace, compute_sha256, resolve_new_file};

use crate::files::MutationContext;
use crate::files::hashline::plan::build_plan;
use crate::files::hashline::stage::stage_hashline_file;
use crate::files::hashline::types::{
    HashlineEffect, HashlineFilePlan, HashlineRegister, HashlineRegisters, HashlineSection,
};
use crate::workspace::change::{LandedChange, commit_journaled};
use crate::workspace::journal::JournalEntry;
use crate::workspace::{EditResult, WorkspaceError, ensure_current_file, replace_path_atomically};

/// Applies all sections of a Hashline patch. The named registers change only on success.
pub(crate) fn apply_hashline(
    workspace: &Workspace,
    sections: &[HashlineSection],
    context: &MutationContext,
    named: &mut HashMap<String, HashlineRegister>,
) -> Result<EditResult, WorkspaceError> {
    context.validate_mode("hashline")?;
    let _coordinator = workspace.acquire_write_guard()?;
    context.ensure_active()?;
    let mut registers = HashlineRegisters {
        named: named.clone(),
        anonymous: None,
    };
    let plans = build_plan(workspace, sections, context, &mut registers)?;
    let result = commit_journaled(
        workspace,
        context,
        plans,
        build_journal_entry,
        |plan, staging| commit_file(workspace, plan, staging),
    )?;
    *named = registers.named;
    Ok(result)
}

fn build_journal_entry(plan: &HashlineFilePlan) -> (JournalEntry, Option<&Path>) {
    let destination = match &plan.effect {
        HashlineEffect::Move(destination) => Some(destination.clone()),
        HashlineEffect::Update | HashlineEffect::Delete => None,
    };
    let staged = plan.effect != HashlineEffect::Update;
    let after = plan
        .text
        .as_ref()
        .map(|text| compute_sha256(text.source.as_bytes()));
    let entry = JournalEntry {
        operation: plan.effect.as_str().to_owned(),
        path: plan.path.clone(),
        destination,
        before: Some(plan.before.clone()),
        after,
        blob: None,
        staged,
    };
    let is_touched = staged || plan.bytes.is_some();
    (entry, is_touched.then_some(plan.target.as_path()))
}

fn commit_file(
    workspace: &Workspace,
    plan: HashlineFilePlan,
    staging: Option<&str>,
) -> Result<LandedChange, WorkspaceError> {
    let HashlineFilePlan {
        path,
        target,
        identity,
        before,
        effect,
        bytes,
        text,
        carried,
        diff,
    } = plan;
    ensure_current_file(&target, &path, &before, &identity)?;
    let operation = effect.as_str();
    let destination = match effect {
        HashlineEffect::Delete => {
            stage_hashline_file(&target, &path, &before, identity, staging)?.remove()?;
            None
        }
        HashlineEffect::Move(destination) => {
            let new_target = resolve_new_file(workspace.root(), &destination, false)?;
            stage_hashline_file(&target, &path, &before, identity, staging)?.move_to(
                &new_target,
                &destination,
                bytes.as_deref(),
            )?;
            Some(destination)
        }
        HashlineEffect::Update => {
            // The identity holds the file open, and Windows does not replace an open file.
            drop(identity);
            if let Some(bytes) = &bytes {
                replace_path_atomically(&target, &path, &before, bytes)?;
            }
            None
        }
    };
    let shown = text.as_ref().zip(carried.as_ref()).map(|(text, carried)| {
        let start = carried.1.start.min(text.count_lines().max(1));
        LineRange {
            start,
            end: carried.1.new_end.max(start),
        }
    });
    Ok(LandedChange {
        path,
        operation,
        destination,
        before_sha256: Some(before),
        text,
        shown,
        carried,
        diff: Some(diff),
    })
}
