use std::fs;
use std::ops::ControlFlow;
use std::path::Path;
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::thread;
use std::time::{Duration, Instant};

use ovid_native_core::{
    Cancellation, ScanSummary, WorkCompletion, WorkControl, WorkspaceEntry, WorkspaceFileType,
};

use crate::search::SearchError;
use crate::search::grep_matcher::compile_pattern;
use crate::search::grep_stream::search_stream;
use crate::search::tests::build_grep_request;

#[test]
fn grep_returns_the_first_match_while_the_walk_runs() {
    let root = tempfile::tempdir().expect("workspace");
    fs::write(root.path().join("match.txt"), "needle\n").expect("match");
    fs::write(root.path().join("other.txt"), "other\n").expect("other");
    let mut request = build_grep_request("needle");
    request.max_grep_matches = 1;
    let compiled = compile_pattern(&request).expect("pattern");
    let control = WorkControl::new(Cancellation::new(), None);
    let walk_ended = AtomicBool::new(false);

    let walk = |visit: &mut dyn FnMut(WorkspaceEntry) -> ControlFlow<()>| {
        for index in 0..100_000 {
            let name = if index == 0 { "match.txt" } else { "other.txt" };
            if visit(build_entry(root.path(), name, name)).is_break() {
                return Ok(ControlFlow::Break(()));
            }
        }
        walk_ended.store(true, Ordering::Relaxed);
        Ok(ControlFlow::Continue(ScanSummary {
            scanned_entries: 100_000,
            skipped_entries: 0,
            completion: WorkCompletion::Complete,
        }))
    };
    let (page, completion) =
        search_stream(walk, &request, &compiled.matcher, &control).expect("search");
    let result = page.finish(&request, &compiled, completion);

    assert!(!walk_ended.load(Ordering::Relaxed));
    assert_eq!(result.files.len(), 1);
    assert_eq!(result.files[0].path, "match.txt");
    assert_eq!(result.next_file_offset, Some(1));
}

#[test]
fn grep_deadline_returns_a_path_ordered_prefix() {
    let root = tempfile::tempdir().expect("workspace");
    fs::write(root.path().join("match.txt"), "needle\n").expect("match");
    let mut request = build_grep_request("needle");
    request.file_limit = usize::MAX;
    request.max_grep_matches = usize::MAX;
    let compiled = compile_pattern(&request).expect("pattern");
    let control = WorkControl::new(Cancellation::new(), Some(Duration::from_millis(50)));

    let walk = |visit: &mut dyn FnMut(WorkspaceEntry) -> ControlFlow<()>| {
        let mut index = 0;
        loop {
            if visit(build_entry(
                root.path(),
                "match.txt",
                &format!("{index:08}"),
            ))
            .is_break()
            {
                return Ok(ControlFlow::Break(()));
            }
            index += 1;
        }
    };
    let (page, completion) =
        search_stream(walk, &request, &compiled.matcher, &control).expect("search");
    let result = page.finish(&request, &compiled, completion);
    let expected = (0..result.files.len()).map(|index| format!("{index:08}"));

    assert_eq!(completion, WorkCompletion::DeadlineReached);
    assert!(
        result
            .files
            .iter()
            .map(|file| file.path.clone())
            .eq(expected)
    );
    assert_eq!(result.next_file_offset, Some(result.files.len()));
}

#[test]
fn grep_observes_cancellation_within_50_ms() {
    let root = tempfile::tempdir().expect("workspace");
    fs::write(root.path().join("match.txt"), "needle\n").expect("match");
    let mut request = build_grep_request("needle");
    request.file_limit = usize::MAX;
    request.max_grep_matches = usize::MAX;
    let compiled = compile_pattern(&request).expect("pattern");
    let control = WorkControl::new(request.cancellation.clone(), None);
    let sent = AtomicUsize::new(0);

    let walk = |visit: &mut dyn FnMut(WorkspaceEntry) -> ControlFlow<()>| loop {
        sent.fetch_add(1, Ordering::Relaxed);
        if visit(build_entry(root.path(), "match.txt", "match.txt")).is_break() {
            return Ok(ControlFlow::Break(()));
        }
    };
    let (error, cancelled, observed) = thread::scope(|scope| {
        let search = scope.spawn(|| {
            let result = search_stream(walk, &request, &compiled.matcher, &control);
            (result.err(), Instant::now())
        });
        while sent.load(Ordering::Relaxed) < 1_000 {
            thread::yield_now();
        }
        let cancelled = Instant::now();
        request.cancellation.cancel();
        let (error, observed) = search.join().expect("search thread");
        (error, cancelled, observed)
    });

    assert!(matches!(error, Some(SearchError::Cancelled)));
    assert!(observed.duration_since(cancelled) < Duration::from_millis(50));
}

fn build_entry(root: &Path, file: &str, relative: &str) -> WorkspaceEntry {
    WorkspaceEntry {
        path: root.join(file),
        relative: relative.to_owned(),
        file_type: WorkspaceFileType::File,
        size: None,
        modified: None,
    }
}
