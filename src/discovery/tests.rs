use std::fs;
use std::time::Duration;

use ovid_native_core::{Cancellation, WorkCompletion, WorkControl};

use crate::discovery::{
    DiscoveryError, NamedFileRequest, discover_named_files, find_ancestor_entry, read_text_files,
};

fn build_request(limit: usize) -> NamedFileRequest {
    NamedFileRequest {
        filename: "AGENTS.md".to_owned(),
        max_depth: 4,
        limit,
        exclude_directories: Vec::new(),
    }
}

#[test]
fn finds_ancestor_entry_for_directory_and_file_markers() {
    let root = tempfile::tempdir().expect("root");
    let nested = root.path().join("one/two");
    fs::create_dir_all(&nested).expect("nested directory");
    fs::create_dir(root.path().join(".git")).expect("directory marker");

    let found = find_ancestor_entry(&nested, ".git").expect("ancestor lookup");
    assert_eq!(found.as_deref(), Some(root.path()));

    fs::remove_dir(root.path().join(".git")).expect("remove directory marker");
    fs::write(root.path().join(".git"), "gitdir: elsewhere").expect("file marker");
    let found = find_ancestor_entry(&nested, ".git").expect("worktree ancestor lookup");
    assert_eq!(found.as_deref(), Some(root.path()));
    assert!(matches!(
        find_ancestor_entry(&nested, "../.git"),
        Err(DiscoveryError::Configuration(_))
    ));
}

#[test]
fn reads_optional_utf8_files_in_input_order_and_reports_each_skipped_file() {
    let root = tempfile::tempdir().expect("root");
    let build_path = |name: &str| root.path().join(name).to_string_lossy().into_owned();
    let read = |names: &[&str]| {
        read_text_files(
            names.iter().copied().map(build_path).collect(),
            16,
            &WorkControl::new(Cancellation::new(), None),
        )
        .expect("text files")
    };
    fs::write(build_path("first"), "first\r\nline\rend").expect("first file");
    fs::write(build_path("latin"), [0xff]).expect("invalid UTF-8 file");
    fs::write(build_path("large"), "seventeen bytes..").expect("large file");
    fs::create_dir(build_path("folder")).expect("folder");
    fs::write(build_path("last"), "last").expect("last file");

    let batch = read(&["first", "missing", "latin", "large", "folder", "last"]);

    assert_eq!(
        batch.files,
        [
            (build_path("first"), "first\nline\nend".to_owned()),
            (build_path("last"), "last".to_owned())
        ]
    );
    assert_eq!(
        batch.skipped,
        [
            (build_path("latin"), "not valid UTF-8 text".to_owned()),
            (build_path("large"), "larger than 16 bytes".to_owned()),
            (build_path("folder"), "not a regular file".to_owned()),
        ]
    );
}

#[test]
fn a_repository_above_the_repository_of_the_project_hides_no_file() {
    let home = tempfile::tempdir().expect("home");
    let project = home.path().join("project");
    fs::create_dir_all(project.join("src")).expect("project");
    fs::create_dir(home.path().join(".git")).expect("repository marker");
    fs::write(home.path().join(".gitignore"), "*\n").expect("ignore rules");
    fs::create_dir(project.join(".git")).expect("repository marker");
    fs::write(project.join("src/AGENTS.md"), "rules").expect("context file");

    let result = discover_named_files(
        &project,
        &build_request(200),
        &WorkControl::new(Cancellation::new(), None),
    );

    assert_eq!(result.expect("discovery").paths, ["src/AGENTS.md"]);
}

#[test]
fn discovers_named_files_with_ignore_and_requested_directory_exclusions() {
    let root = tempfile::tempdir().expect("root");
    fs::create_dir(root.path().join(".git")).expect("repository marker");
    fs::write(root.path().join(".gitignore"), "AGENTS.md\nvendor/\n").expect("ignore rules");
    for directory in [
        "src",
        "src/nested",
        "vendor",
        "coverage",
        ".hidden",
        "one/two/three/four/five",
        "node_modules/package",
    ] {
        fs::create_dir_all(root.path().join(directory)).expect("context directory");
        fs::write(root.path().join(directory).join("AGENTS.md"), directory).expect("context file");
    }
    fs::write(root.path().join("AGENTS.md"), "root").expect("root context");

    let discover = |exclude_directories: &[&str]| {
        let request = NamedFileRequest {
            exclude_directories: exclude_directories
                .iter()
                .map(|name| (*name).to_owned())
                .collect(),
            ..build_request(200)
        };
        discover_named_files(
            root.path(),
            &request,
            &WorkControl::new(Cancellation::new(), None),
        )
    };

    let result = discover(&[]).expect("default discovery");
    assert_eq!(
        result.paths,
        [
            "coverage/AGENTS.md",
            "node_modules/package/AGENTS.md",
            "src/AGENTS.md",
            "src/nested/AGENTS.md"
        ]
    );
    assert_eq!(result.completion, WorkCompletion::Complete);
    let excluded = discover(&["coverage", "node_modules"]).expect("excluded discovery");
    assert_eq!(excluded.paths, ["src/AGENTS.md", "src/nested/AGENTS.md"]);
    assert!(matches!(
        discover(&["src/nested"]),
        Err(DiscoveryError::Configuration(_))
    ));
}

#[test]
fn named_file_discovery_reports_limits_deadlines_and_cancellation() {
    let root = tempfile::tempdir().expect("root");
    for directory in ["first", "second"] {
        fs::create_dir(root.path().join(directory)).expect("context directory");
        fs::write(root.path().join(directory).join("AGENTS.md"), directory).expect("context file");
    }

    let limited = discover_named_files(
        root.path(),
        &build_request(1),
        &WorkControl::new(Cancellation::new(), None),
    )
    .expect("limited discovery");
    assert_eq!(limited.paths, ["first/AGENTS.md"]);
    assert_eq!(limited.completion, WorkCompletion::FileLimitReached);

    let deadline = discover_named_files(
        root.path(),
        &build_request(200),
        &WorkControl::new(Cancellation::new(), Some(Duration::ZERO)),
    )
    .expect("deadline result");
    assert!(deadline.paths.is_empty());
    assert_eq!(deadline.completion, WorkCompletion::DeadlineReached);

    let cancellation = Cancellation::new();
    cancellation.cancel();
    let cancelled = discover_named_files(
        root.path(),
        &build_request(200),
        &WorkControl::new(cancellation, None),
    );
    assert!(matches!(cancelled, Err(DiscoveryError::Cancelled)));
}
