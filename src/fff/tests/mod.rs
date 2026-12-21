use std::fs;

use ovid_native_core::Workspace;
use tempfile::TempDir;

use crate::fff::engine::NativeFffEngine;
use crate::fff::find::find;
use crate::fff::grep::grep;
use crate::fff::multi_grep::grep_multiple;
use crate::fff::types::{
    FffConfig, FffConstraints, FffFindRequest, FffGrepRequest, FffLimits, FffMultiGrepRequest,
};

mod find_routes;
mod grep_routes;
mod update;

pub(super) fn create_engine(root: &str) -> NativeFffEngine {
    NativeFffEngine::new(
        Workspace::new(root, None).unwrap(),
        FffConfig {
            watch: false,
            enable_content_indexing: true,
            enable_mmap_cache: false,
            initial_scan_timeout_seconds: 10.0,
            search_timeout_seconds: 5.0,
        },
        FffLimits {
            max_results: 200,
            max_matches_per_file: 100,
            max_patterns: 32,
            max_pattern_characters: 1_000,
            max_query_characters: 2_000,
            max_file_bytes: 10 * 1024 * 1024,
            max_context_lines: 10,
            max_search_timeout_seconds: 30.0,
        },
    )
    .unwrap()
}

pub(super) fn build_constraints() -> FffConstraints {
    FffConstraints {
        include: vec![],
        exclude: vec![],
        git_status: None,
    }
}

pub(super) fn create_workspace(files: &[(&str, &str)]) -> (TempDir, NativeFffEngine) {
    let workspace = create_outside(files);
    let engine = create_engine(workspace.path().to_str().unwrap());
    engine.inner.wait_ready(10.0).unwrap();
    (workspace, engine)
}

pub(super) fn create_outside(files: &[(&str, &str)]) -> TempDir {
    let directory = TempDir::new().unwrap();
    for (path, text) in files {
        let path = directory.path().join(path);
        fs::create_dir_all(path.parent().unwrap()).unwrap();
        fs::write(path, text).unwrap();
    }
    directory
}

pub(super) fn format_path(directory: &TempDir) -> String {
    directory.path().display().to_string().replace('\\', "/")
}

#[test]
fn close_prevents_starting_an_index() {
    let directory = TempDir::new().unwrap();
    let engine = create_engine(directory.path().to_str().unwrap());
    engine.inner.close().unwrap();

    assert!(engine.inner.start().is_err());
}

#[test]
fn indexes_and_searches_paths_and_content() {
    let directory = TempDir::new().unwrap();
    fs::write(
        directory.path().join("credential_resolver.py"),
        "class CredentialResolver:\n    pass\n",
    )
    .unwrap();
    let engine = create_engine(directory.path().to_str().unwrap());
    engine.inner.wait_ready(10.0).unwrap();

    let found = find(
        &engine.inner,
        FffFindRequest {
            query: "credentail resolver".to_owned(),
            constraints: build_constraints(),
            kind: "file".to_owned(),
            offset: 0,
            limit: 20,
        },
    )
    .unwrap();
    assert_eq!(found.0[0].0, "credential_resolver.py");

    let result = grep(
        &engine.inner,
        FffGrepRequest {
            query: "CredentialResolver".to_owned(),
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
            classify_definitions: true,
        },
        Default::default(),
    )
    .unwrap();
    assert_eq!(result.0[0].0, "credential_resolver.py");
    assert!(result.0[0].9);
}

#[test]
fn multi_grep_treats_patterns_as_literals() {
    let directory = TempDir::new().unwrap();
    fs::write(
        directory.path().join("names.txt"),
        "credential_resolver\nCredentialResolver\na+b\n",
    )
    .unwrap();
    let engine = create_engine(directory.path().to_str().unwrap());
    engine.inner.wait_ready(10.0).unwrap();

    let result = grep_multiple(
        &engine.inner,
        FffMultiGrepRequest {
            patterns: vec!["credential_resolver".to_owned(), "a+b".to_owned()],
            constraints: build_constraints(),
            smart_case: true,
            file_offset: 0,
            limit: 20,
            matches_per_file: 10,
            context_before: 0,
            context_after: 0,
            max_file_bytes: 1024,
            timeout_seconds: 5.0,
            classify_definitions: false,
        },
        Default::default(),
    )
    .unwrap();

    assert_eq!(result.0.len(), 2);
}
