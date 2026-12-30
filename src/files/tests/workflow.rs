use std::fs;

use ovid_native_core::{Cancellation, LineEnding, LineRange};

use crate::files::file_mutations::write_text_file;
use crate::files::patch::{
    PatchOperation, PatchOperationKind, apply_patch_operations, parse_apply_patch,
    parse_structured_patch,
};
use crate::files::replace::replace_text;
use crate::files::{EditPolicy, FilesState, MutationContext};
use crate::workspace::tests::{create_workspace, read_text};
use crate::workspace::{WorkspaceError, WorkspaceTextSerialization, read_file};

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

fn build_creation(path: &str, body: String) -> PatchOperation {
    PatchOperation {
        kind: PatchOperationKind::Create,
        path: path.to_owned(),
        destination: None,
        body: Some(body),
    }
}

#[test]
fn workspace_reads_normalized_source_and_whole_file_writes_keep_its_disk_form() {
    let (root, workspace) =
        create_workspace(&[("source.txt", "\u{feff}one\r\ntwo\r\n"), ("empty.txt", "")]);

    let first_line = LineRange { start: 1, end: 1 };
    let partial = read_file(&workspace, "source.txt", &[first_line], None).expect("partial read");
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

    let context = capture_write_context(&FilesState::new(workspace.clone()));
    let result = write_text_file(&workspace, "source.txt", "new\nsource\n", &context)
        .expect("overwrite text");
    assert_eq!(read_text(&root, "source.txt"), "\u{feff}new\r\nsource\r\n");
    assert_eq!(result.changes[0].operation, "update");
    assert_eq!(result.post_edit_sources[0].lines[1].text, "source");

    write_text_file(&workspace, "empty.txt", "one\r\n", &context).expect("overwrite empty");
    assert_eq!(read_text(&root, "empty.txt"), "one\r\n");
}

#[test]
fn mutations_retain_captured_mode_and_policy_contexts() {
    let (root, workspace) = create_workspace(&[("source.txt", "source\n")]);
    let files = FilesState::new(workspace.clone());
    let replace = |old: &str, new: &str, context: &MutationContext| {
        replace_text(&workspace, "source.txt", old, new, false, context)
    };
    read_file(&workspace, "source.txt", &[], None).expect("observation");
    let captured_mode = capture_context(&files, "replace");
    files.set_edit_mode("patch").expect("mode change");

    let mode_result = replace("source", "changed", &captured_mode).expect("captured mode");
    assert_eq!(mode_result.mode, "replace");
    assert_eq!(mode_result.mode_generation, captured_mode.mode_generation);

    let fuzzy = EditPolicy {
        allow_fuzzy_replace: true,
        fuzzy_replace_threshold: 0.5,
        ..EditPolicy::default()
    };
    files.set_edit_policy(fuzzy).expect("policy change");

    let captured = replace("chnged", "new", &captured_mode);
    let current = capture_context(&files, "replace");
    let updated = replace("chnged", "new", &current).expect("current policy");
    assert!(matches!(captured, Err(WorkspaceError::Patch(_))));
    assert_eq!(updated.matching_strategy, Some("fuzzy"));

    let captured_direct_policy = capture_write_context(&files);
    let revoked = EditPolicy {
        create_parent_directories: false,
        ..EditPolicy::default()
    };
    files.set_edit_policy(revoked).expect("policy revocation");

    write_text_file(
        &workspace,
        "nested/created.txt",
        "created",
        &captured_direct_policy,
    )
    .expect("captured direct policy");
    assert!(root.path().join("nested/created.txt").exists());
}

#[test]
fn cancelled_mutation_does_not_create_a_file() {
    let (root, workspace) = create_workspace(&[]);
    let mutation = capture_context(&FilesState::new(workspace.clone()), "apply_patch");
    mutation.cancellation.cancel();

    assert!(matches!(
        write_text_file(&workspace, "cancelled.txt", "content", &mutation),
        Err(WorkspaceError::Cancelled)
    ));
    assert!(!root.path().join("cancelled.txt").exists());
}

#[test]
fn structured_patch_preflights_every_operation_before_commit() {
    let (root, workspace) =
        create_workspace(&[("source.txt", "one\ntwo\n"), ("existing.txt", "existing\n")]);
    read_file(&workspace, "source.txt", &[], None).expect("source observation");
    let mutation = capture_context(&FilesState::new(workspace.clone()), "patch");
    let invalid = parse_apply_patch(
        "*** Begin Patch\n*** Update File: source.txt\n@@\n-one\n+changed\n*** Add File: existing.txt\n+duplicate\n*** End Patch",
    )
    .expect("parsed patch");

    let failure = apply_patch_operations(&workspace, &invalid, &mutation, "patch");
    assert!(matches!(failure, Err(WorkspaceError::Write(_))));
    assert_eq!(read_text(&root, "source.txt"), "one\ntwo\n");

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
    assert_eq!(read_text(&root, "moved.txt"), "changed\ntwo\n");
}

#[test]
fn fuzzy_patch_keeps_the_text_of_a_context_line_that_differs() {
    let (root, workspace) = create_workspace(&[("source.txt", "key = value-1\nport = 1\nend\n")]);
    let files = FilesState::new(workspace.clone());
    let fuzzy = EditPolicy {
        allow_fuzzy_replace: true,
        fuzzy_replace_threshold: 0.7,
        ..EditPolicy::default()
    };
    files.set_edit_policy(fuzzy).expect("policy change");
    read_file(&workspace, "source.txt", &[], None).expect("observation");
    let diff = "@@\n key = [value]\n-port = 1\n+port = 2\n+host = 3";
    let edits = [("update".to_owned(), Some(diff.to_owned()), None)];
    let operations = parse_structured_patch("source.txt", &edits).expect("patch");

    apply_patch_operations(
        &workspace,
        &operations,
        &capture_context(&files, "patch"),
        "patch",
    )
    .expect("patch");

    assert_eq!(
        read_text(&root, "source.txt"),
        "key = value-1\nport = 2\nhost = 3\nend\n"
    );
}

#[test]
fn patch_limits_and_destination_conflicts_fail_before_commit() {
    let (root, workspace) = create_workspace(&[("source.txt", "one\n")]);
    read_file(&workspace, "source.txt", &[], None).expect("source observation");
    let mutation = capture_context(&FilesState::new(workspace.clone()), "apply_patch");
    let apply = |operations: &[PatchOperation]| {
        apply_patch_operations(&workspace, operations, &mutation, "apply_patch")
    };
    let too_many = (0..257)
        .map(|index| build_creation(&format!("{index}.txt"), "content".to_owned()))
        .collect::<Vec<_>>();
    let too_large = [build_creation("large.txt", "x".repeat(4 * 1024 * 1024 + 1))];
    let destination_conflict = parse_apply_patch(
        "*** Begin Patch\n*** Add File: moved.txt\n+created\n*** Update File: source.txt\n*** Move to: moved.txt\n@@\n-one\n+changed\n*** End Patch",
    )
    .expect("conflicting patch");
    let alias_conflict = [
        build_creation("./created.txt", "first".to_owned()),
        build_creation("created.txt", "second".to_owned()),
    ];
    let creation_with_destination = [PatchOperation {
        destination: Some("ignored.txt".to_owned()),
        ..build_creation("created.txt", "created".to_owned())
    }];

    for operations in [&too_many[..], &too_large[..]] {
        assert!(matches!(apply(operations), Err(WorkspaceError::Limit(_))));
    }
    for operations in [
        &destination_conflict[..],
        &alias_conflict[..],
        &creation_with_destination[..],
    ] {
        assert!(matches!(apply(operations), Err(WorkspaceError::Patch(_))));
    }
    let names = fs::read_dir(root.path()).expect("workspace").count();
    assert_eq!(names, 1);
    assert_eq!(read_text(&root, "source.txt"), "one\n");
}
