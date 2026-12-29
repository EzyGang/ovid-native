use std::fs;

use crate::fff::engine::FffEngine;
use crate::fff::tests::{build_options, create_workspace, run_find, run_grep};
use crate::fff::update::update_paths;

#[test]
fn update_paths_indexes_edits_and_admitted_new_files_without_rescan() {
    let (directory, engine) =
        create_workspace(&[("edited.txt", "before\n"), (".ignore", "generated.txt\n")]);
    fs::write(directory.path().join("edited.txt"), "fresh_token\n").unwrap();
    fs::create_dir(directory.path().join("nested")).unwrap();
    fs::write(directory.path().join("nested/created.txt"), "fresh_token\n").unwrap();
    fs::write(directory.path().join("generated.txt"), "fresh_token\n").unwrap();

    let applied = update_paths(
        &engine,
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
    let (directory, engine) =
        create_workspace(&[("deleted.txt", "token\n"), ("source.txt", "token\n")]);
    fs::remove_file(directory.path().join("deleted.txt")).unwrap();
    fs::rename(
        directory.path().join("source.txt"),
        directory.path().join("target.txt"),
    )
    .unwrap();

    let applied = update_paths(
        &engine,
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
    let (directory, engine) = create_workspace(&[("vanished.txt", "token\n")]);
    fs::remove_file(directory.path().join("vanished.txt")).unwrap();

    let applied = update_paths(&engine, vec![("vanished.txt".to_owned(), false)]).unwrap();

    assert!(!applied);
}

#[test]
fn update_paths_rejects_a_closed_engine() {
    let (_directory, engine) = create_workspace(&[]);
    engine.close().unwrap();

    assert!(update_paths(&engine, Vec::new()).is_err());
}

#[test]
fn search_drops_a_watcher_entry_whose_file_is_gone() {
    let (directory, engine) = create_workspace(&[]);
    let temporary = directory.path().join(".tmpAbC123");
    fs::write(&temporary, "token\n").unwrap();
    add_watcher_entry(&engine, ".tmpAbC123");
    fs::rename(&temporary, directory.path().join("created.txt")).unwrap();

    let applied = update_paths(&engine, vec![("created.txt".to_owned(), false)]).unwrap();

    assert!(applied);
    assert_eq!(find_paths(&engine, "txt"), ["created.txt"]);
    assert_eq!(grep_paths(&engine, "token"), ["created.txt"]);
}

#[test]
fn search_keeps_a_watcher_entry_whose_file_exists() {
    let (directory, engine) = create_workspace(&[]);
    fs::write(directory.path().join("kept.txt"), "token\n").unwrap();
    add_watcher_entry(&engine, "kept.txt");

    assert_eq!(find_paths(&engine, "txt"), ["kept.txt"]);
}

fn add_watcher_entry(engine: &FffEngine, relative: &str) {
    let mut guard = engine.picker.write().unwrap();
    let picker = guard.as_mut().unwrap();
    let path = picker.base_path().join(relative);
    assert!(picker.handle_create_or_modify(path).is_some());
}

fn grep_paths(engine: &FffEngine, query: &str) -> Vec<String> {
    let result = run_grep(engine, query, "plain", build_options(&[])).unwrap();
    let mut paths: Vec<String> = result
        .matches
        .into_iter()
        .map(|matched| matched.path)
        .collect();
    paths.sort();
    paths
}

fn find_paths(engine: &FffEngine, query: &str) -> Vec<String> {
    let result = run_find(engine, query, &[], (0, 20));
    let mut paths: Vec<String> = result
        .matches
        .into_iter()
        .map(|matched| matched.path)
        .collect();
    paths.sort();
    paths
}
