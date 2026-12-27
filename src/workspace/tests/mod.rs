use std::fs;

use ovid_native_core::{
    Cancellation, LineRange, WorkControl, Workspace, WorkspacePolicy, compute_sha256,
};

use crate::workspace::{
    ReadExtent, WorkspaceError, preflight_write, read_bytes, read_content, read_file, replace_file,
};

mod directory_tree;
mod file_diff;
mod hashline;
mod hashline_rejection;
mod journal;
mod observation;
mod observation_carry;
mod patch_paths;
mod rehydration;
mod workflow;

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

    let result = read_file(
        &workspace,
        "large.txt",
        &[LineRange { start: 3, end: 3 }],
        None,
    )
    .expect("range read");

    assert_eq!(result.total_lines, 3);
    assert_eq!(result.lines.len(), 1);
    assert_eq!(result.lines[0].number, 3);
    assert_eq!(result.lines[0].text, "three");
    assert!(result.observation.is_none());
    assert!(!result.editable);
}

#[test]
fn workspace_reads_stop_at_the_rendered_budget() {
    let root = tempfile::tempdir().expect("workspace");
    fs::write(root.path().join("source.txt"), "alpha\nbravo\ncharlie\n").expect("source");
    let workspace = Workspace::new(&root.path().to_string_lossy(), None).expect("workspace");

    let observed = read_file(&workspace, "source.txt", &[], Some(22)).expect("observed read");
    workspace
        .set_policy(WorkspacePolicy {
            max_observation_file_bytes: 4,
            ..WorkspacePolicy::default()
        })
        .expect("read policy");
    let unobserved = read_file(&workspace, "source.txt", &[], Some(22)).expect("unobserved read");

    let numbers = |lines: &[ovid_native_core::RenderedLine]| {
        lines.iter().map(|line| line.number).collect::<Vec<_>>()
    };
    assert_eq!(numbers(&observed.lines), [1, 2]);
    assert!(!observed.complete_presentation);
    assert_eq!(numbers(&unobserved.lines), [1, 2]);
}

#[test]
fn workspace_reads_contained_bytes_within_the_limit() {
    let root = tempfile::tempdir().expect("workspace");
    fs::write(root.path().join("doc.bin"), b"%PDF\0body").expect("document");
    let workspace = Workspace::new(&root.path().to_string_lossy(), None).expect("workspace");

    let complete = read_bytes(
        &workspace,
        "./doc.bin",
        ReadExtent::Complete { max_bytes: 9 },
    )
    .expect("complete read");
    let head =
        read_bytes(&workspace, "doc.bin", ReadExtent::Prefix { max_bytes: 4 }).expect("head read");
    let large = read_bytes(&workspace, "doc.bin", ReadExtent::Complete { max_bytes: 8 });
    let outside = read_bytes(
        &workspace,
        "../doc.bin",
        ReadExtent::Complete { max_bytes: 9 },
    );

    assert_eq!(
        (
            complete.path.as_str(),
            complete.bytes.as_slice(),
            complete.size
        ),
        ("doc.bin", b"%PDF\0body".as_slice(), 9)
    );
    assert_eq!((head.bytes.as_slice(), head.size), (b"%PDF".as_slice(), 9));
    assert!(
        matches!(large, Err(WorkspaceError::Limit(message)) if message.contains("over the read limit"))
    );
    assert!(matches!(outside, Err(WorkspaceError::Path(_))));
}

#[test]
fn workspace_preflights_and_atomically_replaces_content() {
    let root = tempfile::tempdir().expect("workspace");
    let path = root.path().join("source.txt");
    fs::write(&path, "before").expect("source");
    let workspace = Workspace::new(&root.path().to_string_lossy(), None).expect("workspace");
    preflight_write(workspace.root(), "source.txt", &compute_sha256(b"before")).expect("preflight");
    fs::write(&path, "changed").expect("concurrent change");
    assert!(matches!(
        replace_file(
            workspace.root(),
            "source.txt",
            &compute_sha256(b"before"),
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
            &compute_sha256(b"before"),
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
        &compute_sha256(b"before"),
        b"after",
        &Cancellation::new(),
    )
    .expect("replace");

    assert_eq!(fs::read_to_string(path).expect("updated source"), "after");
}
