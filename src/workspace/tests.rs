use std::fs;

use ovid_native_core::{Cancellation, LineRange, WorkControl, Workspace, WorkspacePolicy, sha256};

use crate::workspace::{
    ReadExtent, WorkspaceError, preflight_write, read_content, read_file, replace_file,
};

#[test]
fn workspace_classifies_bounded_content() {
    let root = tempfile::tempdir().expect("workspace");
    let path = root.path().join("content.bin");
    fs::write(&path, b"abc\0def").expect("content");
    let control = WorkControl::new(Cancellation::new(), None);

    let prefix =
        read_content(&path, ReadExtent::Prefix { max_bytes: 4 }, &control).expect("prefix");
    assert_eq!(prefix.searched_bytes, 4);
    assert_eq!(prefix.total_bytes, 7);
    assert!(!prefix.complete);
    assert!(prefix.binary);

    let complete =
        read_content(&path, ReadExtent::Complete { max_bytes: 10 }, &control).expect("complete");
    assert!(complete.complete);
}

#[test]
fn workspace_streams_selected_lines_from_unobserved_files() {
    let root = tempfile::tempdir().expect("workspace");
    let path = root.path().join("large.txt");
    fs::write(&path, b"\xef\xbb\xbfone\r\ntwo\r\nthree\r\n").expect("source");
    let workspace = Workspace::new(&root.path().to_string_lossy(), None).expect("workspace");
    workspace
        .set_policy(WorkspacePolicy {
            max_read_bytes: 5,
            max_observation_file_bytes: 4,
            ..WorkspacePolicy::default()
        })
        .expect("read policy");

    let result =
        read_file(&workspace, "large.txt", &[LineRange { start: 3, end: 3 }]).expect("range read");

    assert_eq!(result.total_lines, 3);
    assert_eq!(result.lines.len(), 1);
    assert_eq!(result.lines[0].number, 3);
    assert_eq!(result.lines[0].text, "three");
    assert!(result.observation.is_none());
    assert!(!result.editable);
}

#[test]
fn workspace_preflights_and_atomically_replaces_content() {
    let root = tempfile::tempdir().expect("workspace");
    let path = root.path().join("source.txt");
    fs::write(&path, "before").expect("source");
    let workspace = Workspace::new(&root.path().to_string_lossy(), None).expect("workspace");
    preflight_write(workspace.root(), "source.txt", &sha256(b"before")).expect("preflight");
    fs::write(&path, "changed").expect("concurrent change");
    assert!(matches!(
        replace_file(
            workspace.root(),
            "source.txt",
            &sha256(b"before"),
            b"after",
            &Cancellation::new(),
        ),
        Err(WorkspaceError::Stale(_))
    ));
    assert_eq!(fs::read_to_string(&path).expect("stale source"), "changed");

    fs::write(&path, "before").expect("restored source");
    let cancelled = Cancellation::new();
    cancelled.cancel();
    assert!(matches!(
        replace_file(
            workspace.root(),
            "source.txt",
            &sha256(b"before"),
            b"after",
            &cancelled,
        ),
        Err(WorkspaceError::Cancelled)
    ));
    assert_eq!(
        fs::read_to_string(&path).expect("cancelled source"),
        "before"
    );

    replace_file(
        workspace.root(),
        "source.txt",
        &sha256(b"before"),
        b"after",
        &Cancellation::new(),
    )
    .expect("replace");

    assert_eq!(fs::read_to_string(path).expect("updated source"), "after");
}
