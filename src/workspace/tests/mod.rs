use std::fs;

use ovid_native_core::{
    Cancellation, LineRange, WorkControl, Workspace, WorkspacePolicy, compute_sha256,
};
use tempfile::TempDir;

use crate::workspace::{
    WorkspaceError, preflight_write, read_bytes, read_content, read_file, replace_file,
};

mod change;
mod directory_tree;
mod file_diff;
mod hashline;
mod hashline_rejection;
mod journal;
mod observation;
mod observation_carry;
mod patch_paths;
mod rehydration;
mod replace;
mod workflow;

fn create_workspace(files: &[(&str, &str)]) -> (TempDir, Workspace) {
    let root = tempfile::tempdir().expect("workspace folder");
    for (path, text) in files {
        fs::write(root.path().join(path), text).expect("source");
    }
    let workspace = Workspace::new(&root.path().to_string_lossy(), None).expect("workspace");
    (root, workspace)
}

fn build_source(lines: usize) -> String {
    (1..=lines)
        .map(|number| format!("line {number}\n"))
        .collect()
}

fn read_text(root: &TempDir, path: &str) -> String {
    fs::read_to_string(root.path().join(path)).expect("source")
}

#[test]
fn workspace_classifies_bounded_content() {
    let (root, _workspace) = create_workspace(&[("content.bin", "abc\0def")]);
    let path = root.path().join("content.bin");
    let control = WorkControl::new(Cancellation::new(), None);

    let prefix = read_content(&path, 4, &control).expect("prefix");
    let complete = read_content(&path, 10, &control).expect("complete");

    assert_eq!(prefix.searched_bytes, 4);
    assert_eq!(prefix.total_bytes, 7);
    assert!(!prefix.complete);
    assert!(prefix.binary);
    assert!(complete.complete);
}

#[test]
fn workspace_streams_selected_lines_from_unobserved_files() {
    let (_root, workspace) = create_workspace(&[("large.txt", "\u{feff}one\r\ntwo\r\nthree\r\n")]);
    workspace
        .set_policy(WorkspacePolicy {
            max_read_bytes: 5,
            max_observation_file_bytes: 4,
            ..WorkspacePolicy::default()
        })
        .expect("read policy");

    let third_line = LineRange { start: 3, end: 3 };
    let result = read_file(&workspace, "large.txt", &[third_line], None).expect("range read");

    assert_eq!(result.total_lines, 3);
    assert_eq!(result.lines.len(), 1);
    assert_eq!(result.lines[0].number, 3);
    assert_eq!(result.lines[0].text, "three");
    assert!(result.observation.is_none());
    assert!(!result.editable);
}

#[test]
fn workspace_reads_stop_at_the_rendered_budget() {
    let (_root, workspace) = create_workspace(&[("source.txt", "alpha\nbravo\ncharlie\n")]);

    let observed = read_file(&workspace, "source.txt", &[], Some(22)).expect("observed read");
    workspace
        .set_policy(WorkspacePolicy {
            max_observation_file_bytes: 4,
            ..WorkspacePolicy::default()
        })
        .expect("read policy");
    let unobserved = read_file(&workspace, "source.txt", &[], Some(22)).expect("unobserved read");

    assert!(observed.lines.iter().map(|line| line.number).eq([1, 2]));
    assert!(!observed.complete_presentation);
    assert!(unobserved.lines.iter().map(|line| line.number).eq([1, 2]));
}

#[test]
fn workspace_reads_contained_bytes_within_the_limit() {
    let (_root, workspace) = create_workspace(&[("doc.bin", "%PDF\0body")]);

    let complete = read_bytes(&workspace, "./doc.bin", 9, false).expect("complete read");
    let head = read_bytes(&workspace, "doc.bin", 4, true).expect("head read");
    let large = read_bytes(&workspace, "doc.bin", 8, false);
    let outside = read_bytes(&workspace, "../doc.bin", 9, false);

    assert_eq!(complete.path, "doc.bin");
    assert_eq!(complete.bytes, b"%PDF\0body");
    assert_eq!(complete.size, 9);
    assert_eq!(head.bytes, b"%PDF");
    assert_eq!(head.size, 9);
    assert!(
        matches!(large, Err(WorkspaceError::Limit(message)) if message.contains("over the read limit"))
    );
    assert!(matches!(outside, Err(WorkspaceError::Path(_))));
}

#[test]
fn workspace_preflights_and_atomically_replaces_content() {
    let (root, workspace) = create_workspace(&[("source.txt", "before")]);
    let digest = compute_sha256(b"before");
    let replace = |cancellation: &Cancellation| {
        replace_file(
            workspace.root(),
            "source.txt",
            &digest,
            b"after",
            cancellation,
        )
    };
    let active = Cancellation::new();
    let cancelled = Cancellation::new();
    cancelled.cancel();

    preflight_write(workspace.root(), "source.txt", &digest).expect("preflight");
    fs::write(root.path().join("source.txt"), "changed").expect("concurrent change");
    assert!(matches!(replace(&active), Err(WorkspaceError::Stale(_))));
    assert_eq!(read_text(&root, "source.txt"), "changed");

    fs::write(root.path().join("source.txt"), "before").expect("restored source");
    assert!(matches!(
        replace(&cancelled),
        Err(WorkspaceError::Cancelled)
    ));
    assert_eq!(read_text(&root, "source.txt"), "before");

    replace(&active).expect("replace");
    assert_eq!(read_text(&root, "source.txt"), "after");
}
