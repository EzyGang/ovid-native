use std::fs;
use std::ops::ControlFlow;
use std::path::{Path, PathBuf};

use tempfile::TempDir;

use crate::{
    Cancellation, MetadataLevel, ScanFileKind, ScanOrder, ScanRequest, ScanResult, WorkCompletion,
    WorkControl, Workspace, WorkspaceError,
};

const NAMES: [&str; 9] = [
    "a",
    "a.rs",
    "a-b",
    "ab.txt",
    "B",
    ".hidden",
    "node_modules",
    "z.rs",
    "z",
];

struct Rng(u64);

struct Fixture {
    root: TempDir,
    _outside: TempDir,
    exact: Vec<String>,
    files: usize,
}

#[test]
fn parallel_scan_equals_the_sequential_walk_for_random_fixtures() {
    for seed in 0..100 {
        let mut rng = Rng(seed);
        let fixture = create_fixture(&mut rng);
        let workspace =
            Workspace::new(&fixture.root.path().to_string_lossy(), None).expect("workspace");
        for _ in 0..4 {
            let request = build_random_request(&mut rng, &fixture);
            let control = WorkControl::new(Cancellation::new(), None);
            let parallel = workspace.scan(&request, &control);
            let sequential = scan_sequentially(&workspace, &request);
            let context = format!("seed {seed}: {request:?}");

            match (request.order, &sequential) {
                (ScanOrder::Path, _) => {
                    assert_eq!(
                        format!("{parallel:?}"),
                        format!("{sequential:?}"),
                        "{context}"
                    );
                }
                (ScanOrder::Unordered, Ok(expected))
                    if expected.completion == WorkCompletion::Complete =>
                {
                    let parallel = parallel.expect("unordered scan");
                    assert_eq!(
                        collect_identities(&parallel),
                        collect_identities(expected),
                        "{context}"
                    );
                }
                (ScanOrder::Unordered, _) => (),
            }
        }
    }
}

fn collect_identities(result: &ScanResult) -> (Vec<PathBuf>, usize, usize, WorkCompletion) {
    let mut paths = result
        .entries
        .iter()
        .map(|entry| fs::canonicalize(&entry.path).expect("canonical path"))
        .collect::<Vec<_>>();
    paths.sort();
    (
        paths,
        result.scanned_entries,
        result.skipped_entries,
        result.completion,
    )
}

pub(crate) fn scan_sequentially(
    workspace: &Workspace,
    request: &ScanRequest,
) -> Result<ScanResult, WorkspaceError> {
    let mut entries = Vec::new();
    let control = WorkControl::new(Cancellation::new(), None);
    let walked = workspace.scan_each(request, &control, |entry| {
        entries.push(entry);
        ControlFlow::Continue(())
    })?;
    let ControlFlow::Continue(summary) = walked else {
        panic!("the walk stops only at the end");
    };
    if request.order == ScanOrder::Path {
        entries.sort_by(|left, right| left.relative.cmp(&right.relative));
    }

    Ok(ScanResult {
        entries,
        scanned_entries: summary.scanned_entries,
        skipped_entries: summary.skipped_entries,
        completion: summary.completion,
    })
}

pub(crate) fn build_request(selections: &[&str]) -> ScanRequest {
    ScanRequest {
        selections: selections.iter().map(|value| (*value).to_owned()).collect(),
        include_hidden: false,
        respect_gitignore: true,
        exclude_directories: Vec::new(),
        file_kind: ScanFileKind::Files,
        metadata: MetadataLevel::Size,
        order: ScanOrder::Path,
        max_files: 100_000,
    }
}

fn build_random_request(rng: &mut Rng, fixture: &Fixture) -> ScanRequest {
    let mut pool = vec![".", "*.rs", "**/*.txt", "**/a*", "z/**"];
    pool.extend(fixture.exact.iter().map(String::as_str));
    let selections = (0..=rng.next_below(3))
        .map(|_| pool[rng.next_below(pool.len())])
        .collect::<Vec<_>>();
    let file_kinds = [
        ScanFileKind::Files,
        ScanFileKind::Directories,
        ScanFileKind::FilesAndDirectories,
    ];
    let metadata = [
        MetadataLevel::Minimal,
        MetadataLevel::Size,
        MetadataLevel::Full,
    ];

    ScanRequest {
        include_hidden: rng.next_below(2) == 0,
        respect_gitignore: rng.next_below(2) == 0,
        exclude_directories: vec!["node_modules".to_owned(); rng.next_below(2)],
        file_kind: file_kinds[rng.next_below(3)],
        metadata: metadata[rng.next_below(3)],
        order: [ScanOrder::Path, ScanOrder::Path, ScanOrder::Unordered][rng.next_below(3)],
        max_files: [1 + rng.next_below(3), 1 + rng.next_below(fixture.files + 4)]
            [rng.next_below(2)],
        ..build_request(&selections)
    }
}

fn create_fixture(rng: &mut Rng) -> Fixture {
    let root = tempfile::tempdir().expect("workspace");
    let outside = tempfile::tempdir().expect("outside");
    let mut files = Vec::new();
    populate(rng, root.path(), "", 0, &mut files);
    let mut exact = files.clone();
    if rng.next_below(2) == 0 {
        let rules = ["a.rs\n", "*.txt\n", "a-b/\n"][rng.next_below(3)];
        fs::write(root.path().join(".gitignore"), rules).expect("ignore file");
    }
    if !files.is_empty() && rng.next_below(4) != 0 {
        let target = root.path().join(&files[rng.next_below(files.len())]);
        if link(&target, &root.path().join("link.rs")) {
            exact.extend(vec!["link.rs".to_owned(); 3]);
        }
    }
    if rng.next_below(3) == 0 {
        fs::write(outside.path().join("outside.rs"), "outside").expect("outside file");
        if link(
            &outside.path().join("outside.rs"),
            &root.path().join("m.rs"),
        ) {
            exact.extend(vec!["m.rs".to_owned(); 3]);
        }
    }

    Fixture {
        root,
        _outside: outside,
        exact,
        files: files.len(),
    }
}

fn populate(rng: &mut Rng, root: &Path, prefix: &str, depth: usize, files: &mut Vec<String>) {
    for name in NAMES {
        if rng.next_below(3) != 0 {
            continue;
        }
        let relative = match prefix {
            "" => name.to_owned(),
            _ => format!("{prefix}/{name}"),
        };
        if depth < 3 && rng.next_below(2) == 0 {
            fs::create_dir(root.join(&relative)).expect("directory");
            populate(rng, root, &relative, depth + 1, files);
            continue;
        }
        fs::write(root.join(&relative), &relative).expect("file");
        files.push(relative);
    }
}

#[cfg(unix)]
fn link(target: &Path, path: &Path) -> bool {
    std::os::unix::fs::symlink(target, path).expect("symbolic link");
    true
}

#[cfg(not(unix))]
fn link(_target: &Path, _path: &Path) -> bool {
    false
}

impl Rng {
    fn next_below(&mut self, bound: usize) -> usize {
        self.0 = self.0.wrapping_add(0x9E37_79B9_7F4A_7C15);
        let mut value = self.0;
        value = (value ^ (value >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
        value = (value ^ (value >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
        usize::try_from((value ^ (value >> 31)) % bound as u64).expect("bound fits usize")
    }
}
