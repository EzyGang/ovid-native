use std::cell::Cell;
use std::fs;
use std::panic::{AssertUnwindSafe, catch_unwind};
use std::path::Path;

use ovid_native_core::Workspace;
use tempfile::TempDir;

use crate::files::{FilesState, MutationContext};
use crate::workspace::hashline_types::{HashlineOperation, HashlineSection};
use crate::workspace::journal::{CRASH_HOOK, CrashPoint};
use crate::workspace::read_file;

mod rollback;

thread_local! {
    static CRASH_POINT: Cell<Option<CrashPoint>> = const { Cell::new(None) };
}

fn crash_at<F, T>(point: CrashPoint, operation: F)
where
    F: FnOnce() -> T,
{
    CRASH_HOOK.get_or_init(|| |point| CRASH_POINT.with(|armed| armed.get() == Some(point)));
    CRASH_POINT.with(|armed| armed.set(Some(point)));
    let outcome = catch_unwind(AssertUnwindSafe(operation));
    CRASH_POINT.with(|armed| armed.set(None));
    assert!(outcome.is_err(), "the mutation should stop at {point:?}");
}

fn create_fixture(files: &[(&str, &str)]) -> (TempDir, TempDir) {
    let root = tempfile::tempdir().expect("workspace");
    let state = tempfile::tempdir().expect("state");
    for (path, content) in files {
        fs::write(root.path().join(path), content).expect("source");
    }
    (root, state)
}

fn open(root: &TempDir, state: &TempDir) -> Workspace {
    Workspace::new(
        &root.path().to_string_lossy(),
        Some(state.path().to_path_buf()),
    )
    .expect("workspace")
}

fn capture_context(workspace: &Workspace, mode: &str) -> MutationContext {
    FilesState::new(workspace.clone())
        .capture_mutation(Some(mode.to_owned()))
        .expect("mutation")
}

fn build_section(workspace: &Workspace, path: &str, kind: &str, argument: &str) -> HashlineSection {
    let read = read_file(workspace, path, &[], None).expect("observation");
    let hash = read.lines[0].short_hash.clone();
    let ranged = kind == "put_range";
    HashlineSection {
        path: path.to_owned(),
        tag: read.observation.expect("receipt").tag,
        operations: vec![HashlineOperation {
            kind: kind.to_owned(),
            start: ranged.then_some(1),
            start_hash: ranged.then(|| hash.clone()),
            end: ranged.then_some(1),
            end_hash: ranged.then_some(hash),
            body: if ranged {
                vec![argument.to_owned()]
            } else {
                Vec::new()
            },
            register: None,
            destination: (kind == "move").then(|| argument.to_owned()),
        }],
    }
}

fn apply_hashline_sections(workspace: &Workspace, sections: &[HashlineSection]) {
    let files = FilesState::new(workspace.clone());
    let context = files.capture_mutation(Some("hashline".to_owned()));
    files
        .apply_hashline(sections, &context.expect("mutation"))
        .expect("hashline");
}

fn read(root: &TempDir, path: &str) -> String {
    fs::read_to_string(root.path().join(path)).expect("file")
}

fn list_entries(directory: &Path) -> Vec<String> {
    fs::read_dir(directory).map_or_else(
        |_| Vec::new(),
        |listing| {
            listing
                .map(|item| {
                    item.expect("entry")
                        .file_name()
                        .to_string_lossy()
                        .into_owned()
                })
                .collect()
        },
    )
}

fn recover(root: &TempDir, state: &TempDir) -> Vec<(Vec<String>, Vec<String>)> {
    let reports = crate::workspace::recover(&open(root, state)).expect("recovery");
    assert!(list_entries(&state.path().join("mutations")).is_empty());
    assert!(list_entries(&state.path().join("blobs")).is_empty());
    assert!(
        !list_entries(root.path())
            .iter()
            .any(|name| name.starts_with(".ovid-hashline-"))
    );
    reports
        .into_iter()
        .map(|report| (report.restored, report.conflicts))
        .collect()
}

fn convert_paths(values: &[&str]) -> Vec<String> {
    values.iter().map(|value| (*value).to_owned()).collect()
}

#[test]
fn finished_mutation_keeps_blobs_that_a_leftover_record_names() {
    let (root, state) = create_fixture(&[("a.txt", "same\n"), ("b.txt", "same\n")]);
    let crashed = open(&root, &state);
    let sections = [build_section(&crashed, "a.txt", "put_range", "changed")];
    crash_at(CrashPoint::Landed(0), || {
        apply_hashline_sections(&crashed, &sections)
    });

    let workspace = open(&root, &state);
    apply_hashline_sections(
        &workspace,
        &[build_section(&workspace, "b.txt", "put_range", "edited")],
    );

    assert_eq!(read(&root, "b.txt"), "edited\n");
    assert_eq!(list_entries(&state.path().join("mutations")).len(), 1);
    assert_eq!(list_entries(&state.path().join("blobs")).len(), 1);
    assert_eq!(
        recover(&root, &state),
        vec![(convert_paths(&["a.txt"]), Vec::new())]
    );
    assert_eq!(read(&root, "a.txt"), "same\n");
}

#[test]
fn workspace_without_a_state_dir_does_not_journal() {
    let (root, state) = create_fixture(&[("a.txt", "a\n")]);
    let workspace = Workspace::new(&root.path().to_string_lossy(), None).expect("workspace");
    apply_hashline_sections(
        &workspace,
        &[build_section(&workspace, "a.txt", "put_range", "changed")],
    );

    assert_eq!(read(&root, "a.txt"), "changed\n");
    assert!(
        crate::workspace::recover(&workspace)
            .expect("recovery")
            .is_empty()
    );
    assert!(list_entries(state.path()).is_empty());
}
