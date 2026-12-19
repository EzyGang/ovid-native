use std::fs;

use ovid_native_core::{Cancellation, LineEnding, LineRange, Workspace};

use crate::files::{EditPolicy, FilesState, MutationContext};
use crate::workspace::patch::{PatchOperation, PatchOperationKind};
use crate::workspace::{
    EditResult, WorkspaceError, WorkspaceTextSerialization, apply_patch_operations,
    create_text_file, parse_apply_patch, parse_structured_patch, read_file, replace_text,
    replace_text_file,
};

pub(super) fn capture_context(files: &FilesState, mode: &str) -> MutationContext {
    files
        .capture_mutation(Some(mode.to_owned()))
        .expect("mutation")
}

pub(super) fn capture_write_context(files: &FilesState) -> MutationContext {
    let policy = files.workspace().get_policy().expect("policy");
    let edit_policy = files.get_edit_policy().expect("edit policy");
    MutationContext::write(policy, edit_policy, Cancellation::new())
}

fn replace_source(
    workspace: &Workspace,
    old: &str,
    new: &str,
    context: &MutationContext,
) -> Result<EditResult, WorkspaceError> {
    replace_text(workspace, "source.txt", old, new, false, context)
}

#[test]
fn workspace_reads_normalized_source_and_guards_whole_file_writes() {
    let root = tempfile::tempdir().expect("workspace");
    fs::write(
        root.path().join("source.txt"),
        b"\xef\xbb\xbfone\r\ntwo\r\n",
    )
    .expect("source");
    let workspace = Workspace::new(&root.path().to_string_lossy(), None).expect("workspace");

    let partial = read_file(
        &workspace,
        "source.txt",
        &[LineRange { start: 1, end: 1 }],
        None,
    )
    .expect("partial read");
    assert_eq!(partial.lines.len(), 1);
    assert_eq!(partial.lines[0].text, "one");
    assert!(!partial.complete_presentation);
    assert_eq!(
        partial.serialization,
        Some(WorkspaceTextSerialization {
            bom: true,
            line_ending: LineEnding::CrLf,
            terminal_newline: true,
        })
    );
    let partial_tag = partial.observation.expect("partial observation").tag;
    let replacement = replace_text_file(
        &workspace,
        "source.txt",
        "replacement",
        &partial_tag,
        &capture_write_context(&FilesState::new(workspace.clone())),
    );
    assert!(matches!(replacement, Err(WorkspaceError::UnseenLine(_))));

    let complete = read_file(&workspace, "source.txt", &[], None).expect("complete read");
    let tag = complete.observation.expect("complete observation").tag;
    let result = replace_text_file(
        &workspace,
        "source.txt",
        "replacement\n",
        &tag,
        &capture_write_context(&FilesState::new(workspace.clone())),
    )
    .expect("replace");
    assert_eq!(
        fs::read(root.path().join("source.txt")).expect("source"),
        b"replacement\n"
    );
    assert_eq!(result.changes[0].operation, "update");
    assert_eq!(result.post_edit_sources[0].lines[0].text, "replacement");

    create_text_file(
        &workspace,
        "created.txt",
        "created",
        false,
        &capture_write_context(&FilesState::new(workspace.clone())),
    )
    .expect("create");
    let duplicate = create_text_file(
        &workspace,
        "created.txt",
        "duplicate",
        false,
        &capture_write_context(&FilesState::new(workspace.clone())),
    );
    assert!(matches!(duplicate, Err(WorkspaceError::Write(_))));
}

#[test]
fn replace_requires_current_seen_lines_and_respects_fuzzy_policy() {
    let root = tempfile::tempdir().expect("workspace");
    fs::write(root.path().join("source.txt"), "alpha\nbeta\ngamma\n").expect("source");
    let workspace = Workspace::new(&root.path().to_string_lossy(), None).expect("workspace");
    let files = FilesState::new(workspace.clone());
    read_file(
        &workspace,
        "source.txt",
        &[LineRange { start: 1, end: 1 }],
        None,
    )
    .expect("partial read");

    let unseen = replace_source(
        &workspace,
        "beta",
        "changed",
        &capture_context(&files, "replace"),
    );
    assert!(matches!(unseen, Err(WorkspaceError::UnseenLine(_))));

    read_file(&workspace, "source.txt", &[], None).expect("complete read");
    let missing = replace_source(
        &workspace,
        "betx",
        "changed",
        &capture_context(&files, "replace"),
    );
    assert!(matches!(missing, Err(WorkspaceError::Patch(_))));

    let policy = EditPolicy {
        allow_fuzzy_replace: true,
        fuzzy_replace_threshold: 0.7,
        ..EditPolicy::default()
    };
    files.set_edit_policy(policy).expect("fuzzy policy");
    let fuzzy = replace_source(
        &workspace,
        "betx",
        "changed",
        &capture_context(&files, "replace"),
    )
    .expect("fuzzy replace");
    assert_eq!(fuzzy.matching_strategy.as_deref(), Some("fuzzy"));
    assert_eq!(
        fs::read_to_string(root.path().join("source.txt")).expect("source"),
        "alpha\nchanged\ngamma\n"
    );
}

#[test]
fn mutations_retain_captured_mode_and_policy_contexts() {
    let root = tempfile::tempdir().expect("workspace");
    fs::write(root.path().join("source.txt"), "source\n").expect("source");
    let workspace = Workspace::new(&root.path().to_string_lossy(), None).expect("workspace");
    let files = FilesState::new(workspace.clone());
    read_file(&workspace, "source.txt", &[], None).expect("observation");
    let captured_mode = capture_context(&files, "replace");
    files.set_edit_mode("patch").expect("mode change");

    let mode_result =
        replace_source(&workspace, "source", "changed", &captured_mode).expect("captured mode");
    assert_eq!(mode_result.mode, "replace");
    assert_eq!(mode_result.mode_generation, captured_mode.mode_generation);

    let fuzzy = EditPolicy {
        allow_fuzzy_replace: true,
        fuzzy_replace_threshold: 0.5,
        ..EditPolicy::default()
    };
    files.set_edit_policy(fuzzy).expect("policy change");

    let captured = replace_source(&workspace, "chnged", "new", &captured_mode);
    let current = capture_context(&files, "replace");
    let updated = replace_source(&workspace, "chnged", "new", &current).expect("current policy");
    assert!(matches!(captured, Err(WorkspaceError::Patch(_))));
    assert_eq!(updated.matching_strategy.as_deref(), Some("fuzzy"));

    let parents = EditPolicy {
        create_parent_directories: true,
        ..EditPolicy::default()
    };
    files.set_edit_policy(parents).expect("parent policy");
    let captured_direct_policy = capture_write_context(&files);
    files
        .set_edit_policy(EditPolicy::default())
        .expect("policy revocation");

    create_text_file(
        &workspace,
        "nested/created.txt",
        "created",
        true,
        &captured_direct_policy,
    )
    .expect("captured direct policy");
    assert!(root.path().join("nested/created.txt").exists());
}

#[test]
fn cancelled_mutation_does_not_create_a_file() {
    let root = tempfile::tempdir().expect("workspace");
    let workspace = Workspace::new(&root.path().to_string_lossy(), None).expect("workspace");
    let mutation = capture_context(&FilesState::new(workspace.clone()), "apply_patch");
    mutation.cancellation.cancel();

    assert!(matches!(
        create_text_file(&workspace, "cancelled.txt", "content", false, &mutation),
        Err(WorkspaceError::Cancelled)
    ));
    assert!(!root.path().join("cancelled.txt").exists());
}

#[test]
fn structured_patch_preflights_every_operation_before_commit() {
    let root = tempfile::tempdir().expect("workspace");
    fs::write(root.path().join("source.txt"), "one\ntwo\n").expect("source");
    fs::write(root.path().join("existing.txt"), "existing\n").expect("existing");
    let workspace = Workspace::new(&root.path().to_string_lossy(), None).expect("workspace");
    read_file(&workspace, "source.txt", &[], None).expect("source observation");
    let mutation = capture_context(&FilesState::new(workspace.clone()), "patch");
    let invalid = parse_apply_patch(
        "*** Begin Patch\n*** Update File: source.txt\n@@\n-one\n+changed\n*** Add File: existing.txt\n+duplicate\n*** End Patch",
    )
    .expect("parsed patch");

    let failure = apply_patch_operations(&workspace, &invalid, &mutation, "patch");
    assert!(matches!(failure, Err(WorkspaceError::Write(_))));
    assert_eq!(
        fs::read_to_string(root.path().join("source.txt")).expect("source"),
        "one\ntwo\n"
    );

    let valid = parse_structured_patch(
        "source.txt",
        &[(
            "update".to_owned(),
            Some("@@\n-one\n+changed".to_owned()),
            Some("moved.txt".to_owned()),
        )],
    )
    .expect("structured patch");
    let result =
        apply_patch_operations(&workspace, &valid, &mutation, "patch").expect("move patch");
    assert_eq!(result.changes[0].operation, "move");
    assert!(!root.path().join("source.txt").exists());
    assert_eq!(
        fs::read_to_string(root.path().join("moved.txt")).expect("moved"),
        "changed\ntwo\n"
    );
}

#[test]
fn apply_patch_preserves_authored_order_and_requires_valid_envelope() {
    let root = tempfile::tempdir().expect("workspace");
    let workspace = Workspace::new(&root.path().to_string_lossy(), None).expect("workspace");
    let operations = parse_apply_patch(
        "*** Begin Patch\n*** Add File: first.txt\n+first\n*** Add File: second.txt\n+second\n*** End Patch",
    )
    .expect("apply patch");
    let result = apply_patch_operations(
        &workspace,
        &operations,
        &capture_context(&FilesState::new(workspace.clone()), "apply_patch"),
        "apply_patch",
    )
    .expect("apply operations");

    assert_eq!(result.changes[0].path, "first.txt");
    assert_eq!(result.changes[1].path, "second.txt");
    assert!(result.preflight_complete);
    assert!(result.commit_complete);
    assert!(matches!(
        parse_apply_patch("invalid"),
        Err(WorkspaceError::Patch(_))
    ));
}

#[test]
fn patch_limits_and_destination_conflicts_fail_before_commit() {
    let root = tempfile::tempdir().expect("workspace");
    fs::write(root.path().join("source.txt"), "one\n").expect("source");
    let workspace = Workspace::new(&root.path().to_string_lossy(), None).expect("workspace");
    read_file(&workspace, "source.txt", &[], None).expect("source observation");
    let mutation = capture_context(&FilesState::new(workspace.clone()), "apply_patch");

    let too_many = (0..257)
        .map(|index| PatchOperation {
            kind: PatchOperationKind::Create,
            path: format!("{index}.txt"),
            destination: None,
            body: Some("content".to_owned()),
        })
        .collect::<Vec<_>>();
    assert!(matches!(
        apply_patch_operations(&workspace, &too_many, &mutation, "apply_patch"),
        Err(WorkspaceError::Limit(_))
    ));
    let too_large = [PatchOperation {
        kind: PatchOperationKind::Create,
        path: "large.txt".to_owned(),
        destination: None,
        body: Some("x".repeat(4 * 1024 * 1024 + 1)),
    }];
    assert!(matches!(
        apply_patch_operations(&workspace, &too_large, &mutation, "apply_patch"),
        Err(WorkspaceError::Limit(_))
    ));

    let conflicting = parse_apply_patch(
        "*** Begin Patch\n*** Add File: moved.txt\n+created\n*** Update File: source.txt\n*** Move to: moved.txt\n@@\n-one\n+changed\n*** End Patch",
    )
    .expect("conflicting patch");
    assert!(matches!(
        apply_patch_operations(&workspace, &conflicting, &mutation, "apply_patch"),
        Err(WorkspaceError::Patch(_))
    ));
    assert!(!root.path().join("moved.txt").exists());
    assert_eq!(
        fs::read_to_string(root.path().join("source.txt")).expect("source"),
        "one\n"
    );
    let alias_conflict = [
        PatchOperation {
            kind: PatchOperationKind::Create,
            path: "./created.txt".to_owned(),
            destination: None,
            body: Some("first".to_owned()),
        },
        PatchOperation {
            kind: PatchOperationKind::Create,
            path: "created.txt".to_owned(),
            destination: None,
            body: Some("second".to_owned()),
        },
    ];
    assert!(matches!(
        apply_patch_operations(&workspace, &alias_conflict, &mutation, "apply_patch"),
        Err(WorkspaceError::Patch(_))
    ));
    assert!(!root.path().join("created.txt").exists());

    let invalid_destination = parse_structured_patch(
        "created.txt",
        &[(
            "create".to_owned(),
            Some("+created".to_owned()),
            Some("ignored.txt".to_owned()),
        )],
    )
    .expect("structured patch");
    assert!(matches!(
        apply_patch_operations(&workspace, &invalid_destination, &mutation, "apply_patch"),
        Err(WorkspaceError::Patch(_))
    ));
}
