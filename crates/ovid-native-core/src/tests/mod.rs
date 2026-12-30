use std::fs;

use tempfile::TempDir;

use crate::{
    Cancellation, MetadataLevel, ScanFileKind, ScanOrder, ScanRequest, WorkCompletion, WorkControl,
    Workspace, WorkspaceError,
};

mod scan;
mod scan_deadline;
mod text;
mod workspace;

/// Creates a workspace with one file at each of `paths`. The content of a file is its path.
fn create_workspace(paths: &[&str]) -> (TempDir, Workspace) {
    let root = tempfile::tempdir().expect("workspace folder");
    for path in paths {
        let file = root.path().join(path);
        fs::create_dir_all(file.parent().expect("parent")).expect("directory");
        fs::write(file, path).expect("file");
    }
    let workspace = Workspace::new(&root.path().to_string_lossy(), None).expect("workspace");
    (root, workspace)
}

fn build_scan_request(selections: &[&str]) -> ScanRequest {
    ScanRequest {
        selections: selections.iter().map(|value| (*value).to_owned()).collect(),
        include_hidden: false,
        respect_gitignore: true,
        exclude_directories: vec!["node_modules".to_owned()],
        file_kind: ScanFileKind::Files,
        metadata: MetadataLevel::Size,
        order: ScanOrder::Path,
        max_files: 100_000,
    }
}

#[test]
fn workspace_scan_excludes_requested_directories_unless_selected() {
    let (_root, workspace) = create_workspace(&[
        ".git/config",
        "node_modules/pkg/index.js",
        "vendor/lib.rs",
        "src/a.rs",
    ]);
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
    let (_root, workspace) = create_workspace(&["src/a.rs", "src/nested/b.rs"]);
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
    assert_eq!(result.entries[0].size, Some(8));
    assert_eq!(result.completion, WorkCompletion::Complete);
}

#[test]
fn workspace_prunes_unrelated_selection_subtrees() {
    let unrelated = (0..100)
        .map(|index| format!("unrelated/nested/{index}.txt"))
        .collect::<Vec<_>>();
    let mut paths = unrelated.iter().map(String::as_str).collect::<Vec<_>>();
    paths.push("selected/target.txt");
    let (_root, workspace) = create_workspace(&paths);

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
    let (_root, workspace) = create_workspace(&["a.txt", "b.txt"]);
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
fn workspace_unordered_full_metadata_includes_directories() {
    let (root, workspace) = create_workspace(&[]);
    fs::create_dir(root.path().join("src")).expect("directory");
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

    let (root, workspace) = create_workspace(&[]);
    let (outside, _) = create_workspace(&["outside.txt"]);
    symlink(outside.path(), root.path().join("linked-dir")).expect("directory link");
    symlink(
        outside.path().join("outside.txt"),
        root.path().join("linked-file.txt"),
    )
    .expect("file link");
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

    let (root, workspace) = create_workspace(&["target.txt"]);
    symlink(
        root.path().join("target.txt"),
        root.path().join("linked.txt"),
    )
    .expect("file link");
    let control = WorkControl::new(Cancellation::new(), None);

    let explicit = workspace
        .scan(&build_scan_request(&["linked.txt"]), &control)
        .expect("explicit link");
    let globbed = workspace
        .scan(&build_scan_request(&["*.txt"]), &control)
        .expect("globbed files");

    assert_eq!(explicit.entries[0].relative, "linked.txt");
    assert_eq!(explicit.entries[0].size, Some(10));
    assert_eq!(
        globbed
            .entries
            .iter()
            .map(|entry| entry.relative.as_str())
            .collect::<Vec<_>>(),
        ["target.txt"]
    );
}
