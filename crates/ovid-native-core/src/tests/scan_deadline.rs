use std::fs;
use std::path::Path;
use std::sync::mpsc;
use std::thread;
use std::time::{Duration, Instant};

use tempfile::TempDir;

use crate::{Cancellation, WorkCompletion, WorkControl, Workspace, WorkspaceError};

use super::build_scan_request;
use super::scan::scan_sequentially;

#[test]
fn deadline_scan_returns_a_path_ordered_prefix() {
    let root = create_large_fixture();
    let workspace = Workspace::new(&root.path().to_string_lossy(), None).expect("workspace");
    let request = build_scan_request(&["."]);
    let full = scan_sequentially(&workspace, &request).expect("full scan");
    let mut walk_order = full
        .entries
        .iter()
        .map(|entry| entry.relative.clone())
        .collect::<Vec<_>>();
    walk_order.sort_by(|left, right| Path::new(left).cmp(Path::new(right)));

    let expired = WorkControl::new(Cancellation::new(), Some(Duration::ZERO));
    let stopped = workspace.scan(&request, &expired).expect("expired scan");
    assert_eq!(stopped.completion, WorkCompletion::DeadlineReached);
    for micros in [0, 500, 1_000, 2_000, 4_000, 8_000, 16_000] {
        let control = WorkControl::new(Cancellation::new(), Some(Duration::from_micros(micros)));
        let result = workspace.scan(&request, &control).expect("deadline scan");
        let mut expected = walk_order[..result.entries.len()].to_vec();
        expected.sort();

        let relative = result.entries.iter().map(|entry| entry.relative.clone());
        assert_eq!(relative.collect::<Vec<_>>(), expected, "{micros} µs");
        assert_eq!(result.scanned_entries, result.entries.len());
        assert!(
            result.completion == WorkCompletion::DeadlineReached
                || result.entries.len() == walk_order.len()
        );
    }
}

#[test]
fn scan_observes_cancellation_within_50_ms() {
    let root = create_large_fixture();
    let workspace = Workspace::new(&root.path().to_string_lossy(), None).expect("workspace");
    let cancellation = Cancellation::new();
    let (started, receiver) = mpsc::channel();
    let scanner = {
        let control = WorkControl::new(cancellation.clone(), None);
        thread::spawn(move || {
            loop {
                let _ = started.send(());
                if let Err(error) = workspace.scan(&build_scan_request(&["."]), &control) {
                    return (error, Instant::now());
                }
            }
        })
    };
    receiver.recv().expect("scan started");
    thread::sleep(Duration::from_millis(20));

    let cancelled = Instant::now();
    cancellation.cancel();
    let (error, observed) = scanner.join().expect("scanner");

    assert!(matches!(error, WorkspaceError::Cancelled));
    assert!(observed.duration_since(cancelled) < Duration::from_millis(50));
}

fn create_large_fixture() -> TempDir {
    let root = tempfile::tempdir().expect("workspace");
    for directory in ["a", "a/a", "a-b", "b", "b/a.rs"] {
        fs::create_dir_all(root.path().join(directory)).expect("directory");
        for index in 0..400 {
            fs::write(root.path().join(format!("{directory}/{index}.rs")), "x").expect("file");
        }
    }
    root
}
