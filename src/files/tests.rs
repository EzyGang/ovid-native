use std::fs;

use ovid_native_core::{Workspace, WorkspacePolicy, compute_sha256};

use crate::files::{EditPolicy, FilesState};
use crate::workspace::hashline_types::{HashlineOperation, HashlineSection};
use crate::workspace::{EditResult, WorkspaceError, read_file};

fn build_register_operation(kind: &str, line: usize, hash: &str) -> HashlineOperation {
    let ranged = kind == "cut_range";
    HashlineOperation {
        kind: kind.to_owned(),
        start: Some(line),
        start_hash: Some(hash.to_owned()),
        end: ranged.then_some(line),
        end_hash: ranged.then(|| hash.to_owned()),
        body: Vec::new(),
        register: Some("moved".to_owned()),
        destination: None,
    }
}

fn apply_register_operation(
    files: &FilesState,
    path: &str,
    kind: &str,
    line: usize,
) -> Result<EditResult, WorkspaceError> {
    let read = read_file(files.workspace(), path, &[], None)?;
    let operation = build_register_operation(kind, line, &read.lines[line - 1].short_hash);
    let context = files.capture_mutation(Some("hashline".to_owned()))?;
    files.apply_hashline(
        &[HashlineSection {
            path: path.to_owned(),
            tag: read.observation.expect("receipt").tag,
            operations: vec![operation],
        }],
        &context,
    )
}

#[test]
fn named_registers_persist_across_calls_until_the_files_state_closes() {
    let root = tempfile::tempdir().expect("workspace");
    fs::write(root.path().join("source.txt"), "keep\nmove\n").expect("source");
    fs::write(root.path().join("target.txt"), "target\n").expect("target");
    let workspace = Workspace::new(&root.path().to_string_lossy(), None).expect("workspace");
    let files = FilesState::new(workspace.clone());

    apply_register_operation(&files, "source.txt", "cut_range", 2).expect("cut");
    let other_session = FilesState::new(workspace);
    let unavailable = apply_register_operation(&other_session, "target.txt", "put_end", 1);
    apply_register_operation(&files, "target.txt", "put_end", 1).expect("paste in a later call");
    files.close();
    let closed = apply_register_operation(&files, "target.txt", "put_end", 1);

    assert!(
        matches!(unavailable, Err(WorkspaceError::Patch(message)) if message.contains("@moved"))
    );
    assert_eq!(
        fs::read_to_string(root.path().join("target.txt")).expect("target"),
        "target\nmove\n"
    );
    assert!(matches!(closed, Err(WorkspaceError::Patch(message)) if message.contains("@moved")));
}

#[test]
fn edit_mode_and_edit_policy_changes_do_not_open_the_workspace_lock() {
    let root = tempfile::tempdir().expect("workspace");
    let workspace = Workspace::new(&root.path().to_string_lossy(), None).expect("workspace");
    let digest = compute_sha256(workspace.root().to_string_lossy().as_bytes());
    let lock = std::env::temp_dir().join(format!("ovid-native-workspace-{digest}.lock"));
    let files = FilesState::new(workspace.clone());

    let selection = files.set_edit_mode("hashline").expect("edit mode");
    files
        .register_edit_mode("example.mode")
        .expect("custom mode");
    let policy = files
        .set_edit_policy(EditPolicy {
            allow_fuzzy_replace: true,
            ..EditPolicy::default()
        })
        .expect("edit policy");
    let lock_after_edit_state = lock.exists();
    workspace
        .set_policy(WorkspacePolicy::default())
        .expect("workspace policy");
    let lock_after_workspace_policy = lock.exists();
    fs::remove_file(&lock).expect("lock cleanup");

    assert_eq!(
        (selection.mode.as_str(), selection.generation),
        ("hashline", 2)
    );
    assert_eq!(policy.generation, 2);
    assert!(!lock_after_edit_state);
    assert!(lock_after_workspace_policy);
}

#[test]
fn edit_modes_require_registration_and_an_open_workspace() {
    let root = tempfile::tempdir().expect("workspace");
    let workspace = Workspace::new(&root.path().to_string_lossy(), None).expect("workspace");
    let files = FilesState::new(workspace.clone());

    let unregistered = files.set_edit_mode("example.mode");
    let unnamespaced = files.register_edit_mode("custom");
    let uncaptured = files.capture_mutation(Some("example.mode".to_owned()));
    files
        .register_edit_mode("example.mode")
        .expect("custom mode");
    let captured = files
        .capture_mutation(Some("example.mode".to_owned()))
        .expect("captured custom mode");
    workspace.close();

    assert!(matches!(unregistered, Err(WorkspaceError::EditMode(_))));
    assert!(matches!(unnamespaced, Err(WorkspaceError::EditMode(_))));
    assert!(matches!(uncaptured, Err(WorkspaceError::EditMode(_))));
    assert_eq!(
        (captured.mode.as_str(), captured.mode_generation),
        ("example.mode", 1)
    );
    assert!(matches!(files.get_edit_mode(), Err(WorkspaceError::Closed)));
    assert!(matches!(
        files.get_edit_policy(),
        Err(WorkspaceError::Closed)
    ));
}
