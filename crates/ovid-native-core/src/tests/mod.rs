use std::fs;
use std::time::Duration;

use crate::{
    Cancellation, MetadataLevel, ScanFileKind, ScanOrder, ScanRequest, WorkCompletion, WorkControl,
    Workspace, WorkspaceError,
};

mod scan;
mod scan_deadline;
mod workspace;

fn build_scan_request(selections: &[&str]) -> ScanRequest {
    ScanRequest {
        selections: selections.iter().map(|value| (*value).to_owned()).collect(),
        include_hidden: false,
        respect_gitignore: true,
        exclude_directories: vec!["node_modules".to_owned()],
        file_kind: ScanFileKind::Files,
        metadata: MetadataLevel::Size,
        order: ScanOrder::Path,
        max_files: 100,
    }
}

#[test]
fn workspace_scan_excludes_requested_directories_unless_selected() {
    let root = tempfile::tempdir().expect("workspace");
    for path in [
        ".git/config",
        "node_modules/pkg/index.js",
        "vendor/lib.rs",
        "src/a.rs",
    ] {
        let file = root.path().join(path);
        fs::create_dir_all(file.parent().expect("parent")).expect("directory");
        fs::write(file, "x").expect("file");
    }
    let workspace = Workspace::new(&root.path().to_string_lossy(), None).expect("workspace");
    let scan_paths = |selections: &[&str], excluded: &[&str]| {
        let request = ScanRequest {
            include_hidden: true,
            exclude_directories: excluded.iter().map(|value| (*value).to_owned()).collect(),
            ..build_scan_request(selections)
        };
        workspace
            .scan(&request, &WorkControl::new(Cancellation::new(), None))
            .map(|result| {
                result
                    .entries
                    .into_iter()
                    .map(|entry| entry.relative)
                    .collect::<Vec<_>>()
            })
    };

    assert_eq!(
        scan_paths(&["."], &["node_modules"]).expect("default"),
        ["src/a.rs", "vendor/lib.rs"]
    );
    assert_eq!(
        scan_paths(&["."], &[]).expect("no exclusions"),
        ["node_modules/pkg/index.js", "src/a.rs", "vendor/lib.rs"]
    );
    assert_eq!(
        scan_paths(&["vendor", "src"], &["vendor"]).expect("explicit selection"),
        ["src/a.rs", "vendor/lib.rs"]
    );
    assert!(matches!(
        scan_paths(&["."], &["vendor/lib"]),
        Err(WorkspaceError::Configuration(_))
    ));
}

#[test]
fn workspace_scans_exact_directory_glob_and_multiple_selections() {
    let root = tempfile::tempdir().expect("workspace");
    fs::create_dir_all(root.path().join("src/nested")).expect("source directories");
    fs::write(root.path().join("src/a.rs"), "a").expect("a");
    fs::write(root.path().join("src/nested/b.rs"), "bb").expect("b");
    let workspace = Workspace::new(&root.path().to_string_lossy(), None).expect("workspace");
    let control = WorkControl::new(Cancellation::new(), None);

    let result = workspace
        .scan(&build_scan_request(&["src", "src/**/*.rs"]), &control)
        .expect("scan");
    let paths = result
        .entries
        .iter()
        .map(|entry| entry.relative.as_str())
        .collect::<Vec<_>>();

    assert_eq!(paths, ["src/a.rs", "src/nested/b.rs"]);
    assert_eq!(result.entries[0].size, Some(1));
    assert_eq!(result.completion, WorkCompletion::Complete);
}

#[test]
fn workspace_prunes_unrelated_selection_subtrees() {
    let root = tempfile::tempdir().expect("workspace");
    fs::create_dir_all(root.path().join("selected")).expect("selected directory");
    fs::create_dir_all(root.path().join("unrelated/nested")).expect("unrelated directory");
    fs::write(root.path().join("selected/target.txt"), "target").expect("target");
    for index in 0..100 {
        fs::write(
            root.path().join(format!("unrelated/nested/{index}.txt")),
            "unrelated",
        )
        .expect("unrelated file");
    }
    let workspace = Workspace::new(&root.path().to_string_lossy(), None).expect("workspace");

    for selection in [
        "selected/target.txt",
        r"selected\target.txt",
        "selected",
        "selected/*.txt",
    ] {
        let result = workspace
            .scan(
                &build_scan_request(&[selection]),
                &WorkControl::new(Cancellation::new(), None),
            )
            .expect("scan");

        assert_eq!(result.entries.len(), 1);
        assert_eq!(result.entries[0].relative, "selected/target.txt");
        assert!(result.skipped_entries < 10);
    }
}

#[test]
fn workspace_rejects_traversal_and_reports_limits() {
    let root = tempfile::tempdir().expect("workspace");
    fs::write(root.path().join("a.txt"), "a").expect("a");
    fs::write(root.path().join("b.txt"), "b").expect("b");
    let workspace = Workspace::new(&root.path().to_string_lossy(), None).expect("workspace");
    let control = WorkControl::new(Cancellation::new(), None);

    for traversal in ["../outside", r"..\outside", r"C:\outside"] {
        assert!(matches!(
            workspace.scan(&build_scan_request(&[traversal]), &control),
            Err(WorkspaceError::Path(_))
        ));
    }

    let mut limited = build_scan_request(&["."]);
    limited.max_files = 1;
    let result = workspace.scan(&limited, &control).expect("limited scan");
    assert_eq!(result.entries.len(), 1);
    assert_eq!(result.completion, WorkCompletion::FileLimitReached);
}

#[test]
fn workspace_reports_deadline_and_cancellation() {
    let root = tempfile::tempdir().expect("workspace");
    let workspace = Workspace::new(&root.path().to_string_lossy(), None).expect("workspace");
    let deadline = WorkControl::new(Cancellation::new(), Some(Duration::ZERO));
    let result = workspace
        .scan(&build_scan_request(&["."]), &deadline)
        .expect("deadline result");
    assert_eq!(result.completion, WorkCompletion::DeadlineReached);

    let cancellation = Cancellation::new();
    cancellation.cancel();
    let cancelled = workspace.scan(
        &build_scan_request(&["."]),
        &WorkControl::new(cancellation, None),
    );
    assert!(matches!(cancelled, Err(WorkspaceError::Cancelled)));
}

#[test]
fn workspace_unordered_full_metadata_includes_directories() {
    let root = tempfile::tempdir().expect("workspace");
    fs::create_dir(root.path().join("src")).expect("directory");
    let workspace = Workspace::new(&root.path().to_string_lossy(), None).expect("workspace");
    let mut request = build_scan_request(&["src"]);
    request.file_kind = ScanFileKind::FilesAndDirectories;
    request.metadata = MetadataLevel::Full;
    request.order = ScanOrder::Unordered;

    let result = workspace
        .scan(&request, &WorkControl::new(Cancellation::new(), None))
        .expect("scan");

    assert_eq!(result.entries[0].relative, "src");
    assert!(result.entries[0].modified.is_some());
}

#[cfg(unix)]
#[test]
fn workspace_prunes_directory_symlinks_and_rejects_external_file_symlinks() {
    use std::os::unix::fs::symlink;

    let root = tempfile::tempdir().expect("workspace");
    let outside = tempfile::tempdir().expect("outside");
    fs::write(outside.path().join("outside.txt"), "outside").expect("outside file");
    symlink(outside.path(), root.path().join("linked-dir")).expect("directory link");
    symlink(
        outside.path().join("outside.txt"),
        root.path().join("linked-file.txt"),
    )
    .expect("file link");
    let workspace = Workspace::new(&root.path().to_string_lossy(), None).expect("workspace");
    let control = WorkControl::new(Cancellation::new(), None);

    assert!(matches!(
        workspace.scan(&build_scan_request(&["linked-dir"]), &control),
        Err(WorkspaceError::Path(_))
    ));
    assert!(matches!(
        workspace.scan(&build_scan_request(&["linked-file.txt"]), &control),
        Err(WorkspaceError::Path(_))
    ));
}

#[cfg(unix)]
#[test]
fn workspace_resolves_only_explicit_internal_file_symlinks() {
    use std::os::unix::fs::symlink;

    let root = tempfile::tempdir().expect("workspace");
    fs::write(root.path().join("target.txt"), "target").expect("target");
    symlink(
        root.path().join("target.txt"),
        root.path().join("linked.txt"),
    )
    .expect("file link");
    let workspace = Workspace::new(&root.path().to_string_lossy(), None).expect("workspace");
    let control = WorkControl::new(Cancellation::new(), None);

    let explicit = workspace
        .scan(&build_scan_request(&["linked.txt"]), &control)
        .expect("explicit link");
    let globbed = workspace
        .scan(&build_scan_request(&["*.txt"]), &control)
        .expect("globbed files");

    assert_eq!(explicit.entries[0].relative, "linked.txt");
    assert_eq!(explicit.entries[0].size, Some(6));
    assert_eq!(
        globbed
            .entries
            .iter()
            .map(|entry| entry.relative.as_str())
            .collect::<Vec<_>>(),
        ["target.txt"]
    );
}
