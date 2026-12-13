use std::fs;

use tempfile::TempDir;

use crate::fff::engine::NativeFffEngine;
use crate::fff::find::find;
use crate::fff::grep::grep;
use crate::fff::tests::{build_constraints, create_engine};
use crate::fff::types::{FffFindRequest, FffGrepRequest};
use crate::fff::update::update_paths;

#[test]
fn update_paths_indexes_edits_and_admitted_new_files_without_rescan() {
    let directory = TempDir::new().unwrap();
    fs::write(directory.path().join("edited.txt"), "before\n").unwrap();
    fs::write(directory.path().join(".ignore"), "generated.txt\n").unwrap();
    let engine = create_engine(directory.path().to_str().unwrap());
    engine.inner.wait_ready(10.0).unwrap();
    fs::write(directory.path().join("edited.txt"), "fresh_token\n").unwrap();
    fs::create_dir(directory.path().join("nested")).unwrap();
    fs::write(directory.path().join("nested/created.txt"), "fresh_token\n").unwrap();
    fs::write(directory.path().join("generated.txt"), "fresh_token\n").unwrap();

    let applied = update_paths(
        &engine.inner,
        vec![
            ("edited.txt".to_owned(), false),
            ("nested/created.txt".to_owned(), false),
            ("generated.txt".to_owned(), false),
        ],
    )
    .unwrap();

    assert!(applied);
    assert_eq!(
        grep_paths(&engine, "fresh_token"),
        ["edited.txt", "nested/created.txt"]
    );
    assert!(grep_paths(&engine, "before").is_empty());
}

#[test]
fn update_paths_removes_deleted_and_moved_files() {
    let directory = TempDir::new().unwrap();
    fs::write(directory.path().join("deleted.txt"), "token\n").unwrap();
    fs::write(directory.path().join("source.txt"), "token\n").unwrap();
    let engine = create_engine(directory.path().to_str().unwrap());
    engine.inner.wait_ready(10.0).unwrap();
    fs::remove_file(directory.path().join("deleted.txt")).unwrap();
    fs::rename(
        directory.path().join("source.txt"),
        directory.path().join("target.txt"),
    )
    .unwrap();

    let applied = update_paths(
        &engine.inner,
        vec![
            ("deleted.txt".to_owned(), true),
            ("source.txt".to_owned(), true),
            ("target.txt".to_owned(), false),
        ],
    )
    .unwrap();

    assert!(applied);
    assert_eq!(find_paths(&engine, "txt"), ["target.txt"]);
}

#[test]
fn update_paths_reports_a_rejected_change() {
    let directory = TempDir::new().unwrap();
    fs::write(directory.path().join("vanished.txt"), "token\n").unwrap();
    let engine = create_engine(directory.path().to_str().unwrap());
    engine.inner.wait_ready(10.0).unwrap();
    fs::remove_file(directory.path().join("vanished.txt")).unwrap();

    let applied = update_paths(&engine.inner, vec![("vanished.txt".to_owned(), false)]).unwrap();

    assert!(!applied);
}

#[test]
fn update_paths_rejects_a_closed_engine() {
    let directory = TempDir::new().unwrap();
    let engine = create_engine(directory.path().to_str().unwrap());
    engine.inner.close().unwrap();

    assert!(update_paths(&engine.inner, Vec::new()).is_err());
}

#[test]
fn search_drops_a_watcher_entry_whose_file_is_gone() {
    let directory = TempDir::new().unwrap();
    let engine = create_engine(directory.path().to_str().unwrap());
    engine.inner.wait_ready(10.0).unwrap();
    let temporary = directory.path().join(".tmpAbC123");
    fs::write(&temporary, "token\n").unwrap();
    add_watcher_entry(&engine, ".tmpAbC123");
    fs::rename(&temporary, directory.path().join("created.txt")).unwrap();

    let applied = update_paths(&engine.inner, vec![("created.txt".to_owned(), false)]).unwrap();

    assert!(applied);
    assert_eq!(find_paths(&engine, "txt"), ["created.txt"]);
    assert_eq!(grep_paths(&engine, "token"), ["created.txt"]);
}

#[test]
fn search_keeps_a_watcher_entry_whose_file_exists() {
    let directory = TempDir::new().unwrap();
    let engine = create_engine(directory.path().to_str().unwrap());
    engine.inner.wait_ready(10.0).unwrap();
    fs::write(directory.path().join("kept.txt"), "token\n").unwrap();
    add_watcher_entry(&engine, "kept.txt");

    assert_eq!(find_paths(&engine, "txt"), ["kept.txt"]);
}

fn add_watcher_entry(engine: &NativeFffEngine, relative: &str) {
    let mut guard = engine.inner.picker.write().unwrap();
    let picker = guard.as_mut().unwrap();
    let path = picker.base_path().join(relative);
    assert!(picker.handle_create_or_modify(path).is_some());
}

fn grep_paths(engine: &NativeFffEngine, query: &str) -> Vec<String> {
    let request = FffGrepRequest {
        query: query.to_owned(),
        constraints: build_constraints(),
        mode: "plain".to_owned(),
        smart_case: true,
        file_offset: 0,
        limit: 20,
        matches_per_file: 10,
        context_before: 0,
        context_after: 0,
        max_file_bytes: 1024,
        timeout_seconds: 5.0,
        classify_definitions: false,
    };
    let result = grep(&engine.inner, request, Default::default()).unwrap();
    let mut paths: Vec<String> = result.0.into_iter().map(|matched| matched.0).collect();
    paths.sort();
    paths
}

fn find_paths(engine: &NativeFffEngine, query: &str) -> Vec<String> {
    let request = FffFindRequest {
        query: query.to_owned(),
        constraints: build_constraints(),
        kind: "file".to_owned(),
        offset: 0,
        limit: 20,
    };
    let result = find(&engine.inner, request).unwrap();
    let mut paths: Vec<String> = result.0.into_iter().map(|matched| matched.0).collect();
    paths.sort();
    paths
}
