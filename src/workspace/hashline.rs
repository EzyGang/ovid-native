use std::collections::HashMap;
use std::path::Path;

use ovid_native_core::{
    LineRange, NormalizedText, ObservationReceipt, Workspace, compute_sha256, resolve_new_file,
};

use crate::files::MutationContext;
use crate::workspace::hashline_plan::build_plan;
use crate::workspace::hashline_stage::stage_hashline_file;
use crate::workspace::hashline_types::{HashlineFilePlan, HashlineRegister, HashlineSection};
use crate::workspace::journal::{
    JournalEntry, MutationJournal, begin_mutation, finish_mutation, mark_landed,
};
use crate::workspace::workflows::{build_edit_result, record_post_edit};
use crate::workspace::{
    EditResult, FileChange, PostEditSource, WorkspaceError, compute_file_diff, ensure_current_file,
    replace_path_atomically,
};

pub(crate) fn apply_hashline(
    workspace: &Workspace,
    sections: &[HashlineSection],
    context: &MutationContext,
    registers: &mut HashMap<String, HashlineRegister>,
) -> Result<EditResult, WorkspaceError> {
    context.validate_mode("hashline")?;
    let _coordinator = workspace.acquire_write_guard()?;
    context.ensure_active()?;
    let mut plan = build_plan(workspace, sections, context, registers)?;
    let journal = begin_mutation(workspace, plan.files.iter().map(build_journal_entry))?;
    let committed = commit_hashline_files(workspace, &mut plan.files, context, journal.as_ref());
    let (changes, posts) = finish_mutation(journal, committed)?;
    *registers = plan.named_registers;

    Ok(build_edit_result(context, changes, posts, None, None))
}

fn commit_hashline_files(
    workspace: &Workspace,
    files: &mut [HashlineFilePlan],
    context: &MutationContext,
    journal: Option<&MutationJournal>,
) -> Result<(Vec<FileChange>, Vec<PostEditSource>), WorkspaceError> {
    let pending = files
        .iter()
        .map(|file| file.path.clone())
        .collect::<Vec<_>>();
    let mut changes = Vec::new();
    let mut posts = Vec::new();

    for (index, file) in files.iter_mut().enumerate() {
        context.ensure_active()?;
        let staging = journal.map(|journal| journal.build_staging_name(index));
        match commit_hashline_file(workspace, file, context, staging.as_deref()) {
            Ok((change, post)) => {
                changes.push(change);
                posts.extend(post);
            }
            Err(error) if changes.is_empty() => return Err(error),
            Err(_) => {
                return Err(WorkspaceError::PartialCommit {
                    landed: pending[..index].to_vec(),
                    pending: pending[index..].to_vec(),
                    changes,
                });
            }
        }
        mark_landed(journal, index);
    }

    Ok((changes, posts))
}

fn commit_hashline_file(
    workspace: &Workspace,
    file: &mut HashlineFilePlan,
    context: &MutationContext,
    staging: Option<&str>,
) -> Result<(FileChange, Option<PostEditSource>), WorkspaceError> {
    let before = compute_sha256(file.current.source.as_bytes());
    let identity = file.identity.take().ok_or_else(|| {
        WorkspaceError::Stale(format!(
            "Hashline source identity is unavailable: {}",
            file.path
        ))
    })?;
    ensure_current_file(&file.target, &file.path, &before, &identity)?;
    if file.remove {
        let staged = stage_hashline_file(file, &before, &identity, staging)?;
        drop(identity);
        staged.remove()?;
        let (generation, revision) = workspace.mark_file_changed(&file.path)?;
        return Ok((
            build_file_change(file, "delete", None, &before, None, generation, revision),
            None,
        ));
    }

    let changed = file.final_source != file.current.source;
    let final_path = match file.destination.as_deref() {
        Some(destination) => {
            let destination_path = resolve_new_file(workspace.root(), destination, false)?;
            let staged = stage_hashline_file(file, &before, &identity, staging)?;
            drop(identity);
            staged.move_to(
                &destination_path,
                destination,
                changed.then(|| file.current.serialize_with_current(&file.final_source)),
            )?;
            destination
        }
        None => {
            drop(identity);
            if changed {
                let bytes = file.current.serialize_with_current(&file.final_source);
                replace_path_atomically(&file.target, &file.path, &before, &bytes)?;
            }
            &file.path
        }
    };
    let (generation, revision) = workspace.mark_file_changed(final_path)?;
    let final_text =
        NormalizedText::decode(file.current.serialize_with_current(&file.final_source))?;
    let after = compute_sha256(final_text.source.as_bytes());
    let changed = file.edit_span.map(|span| {
        let start = span.start.min(final_text.count_lines().max(1));
        LineRange {
            start,
            end: span.new_end.max(start),
        }
    });
    let post = record_post_edit(
        workspace,
        final_path,
        &final_text,
        generation,
        changed,
        file.edit_span.map(|span| (&file.authorization, span)),
        &context.policy,
    )?;
    let observation = post.as_ref().map(|source| source.observation.clone());
    let operation = if file.destination.is_some() {
        "move"
    } else {
        "update"
    };
    let change = build_file_change(
        file,
        operation,
        observation,
        &before,
        Some(after),
        generation,
        revision,
    );
    Ok((change, post))
}

fn build_journal_entry(file: &HashlineFilePlan) -> (JournalEntry, Option<&Path>) {
    let staged = file.remove || file.destination.is_some();
    let touched = staged || file.final_source != file.current.source;
    let operation = match (file.remove, file.destination.is_some()) {
        (true, _) => "delete",
        (false, true) => "move",
        (false, false) => "update",
    };
    let entry = JournalEntry {
        staged,
        ..JournalEntry::new(
            operation,
            &file.path,
            file.destination.clone(),
            Some(compute_sha256(file.current.source.as_bytes())),
            (!file.remove).then(|| compute_sha256(file.final_source.as_bytes())),
        )
    };
    (entry, touched.then_some(file.target.as_path()))
}

fn build_file_change(
    file: &HashlineFilePlan,
    operation: &str,
    observation: Option<ObservationReceipt>,
    before: &str,
    after: Option<String>,
    file_generation: u64,
    revision: u64,
) -> FileChange {
    let final_source = match file.remove {
        true => "",
        false => &file.final_source,
    };
    FileChange {
        path: file.path.clone(),
        operation: operation.to_owned(),
        destination: file.destination.clone(),
        before_sha256: Some(before.to_owned()),
        after_sha256: after,
        observation,
        file_generation,
        revision,
        diff: Some(compute_file_diff(&file.current.source, final_source)),
    }
}
