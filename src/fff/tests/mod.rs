use std::fs;

use ovid_native_core::{Cancellation, Workspace};
use tempfile::TempDir;

use crate::fff::FffError;
use crate::fff::engine::FffEngine;
use crate::fff::find::find;
use crate::fff::grep::grep;
use crate::fff::types::{
    FffConfig, FffConstraints, FffFindRequest, FffFindResult, FffGrepOptions, FffGrepRequest,
    FffGrepResult, FffLimits,
};

mod find_routes;
mod grep_routes;
mod update;

fn create_engine(root: &TempDir) -> FffEngine {
    FffEngine::new(
        Workspace::new(root.path().to_str().unwrap(), None).unwrap(),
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

/// Returns a folder with `files` and an engine with a complete index of the folder.
fn create_workspace(files: &[(&str, &str)]) -> (TempDir, FffEngine) {
    let workspace = create_folder(files);
    let engine = create_engine(&workspace);
    engine.wait_ready(10.0).unwrap();
    (workspace, engine)
}

fn create_folder(files: &[(&str, &str)]) -> TempDir {
    let directory = TempDir::new().unwrap();
    for (path, text) in files {
        let path = directory.path().join(path);
        fs::create_dir_all(path.parent().unwrap()).unwrap();
        fs::write(path, text).unwrap();
    }
    directory
}

fn build_options(include: &[String]) -> FffGrepOptions {
    FffGrepOptions {
        constraints: FffConstraints {
            include: include.to_vec(),
            ..FffConstraints::default()
        },
        smart_case: true,
        file_offset: 0,
        limit: 20,
        matches_per_file: 10,
        context_before: 0,
        context_after: 1,
        max_file_bytes: 1024,
        timeout_seconds: 5.0,
        classify_definitions: false,
    }
}

fn run_grep(
    engine: &FffEngine,
    query: &str,
    mode: &str,
    options: FffGrepOptions,
) -> Result<FffGrepResult, FffError> {
    let request = FffGrepRequest {
        query: query.to_owned(),
        mode: mode.to_owned(),
        options,
    };
    grep(engine, &request, &Cancellation::new())
}

fn run_find(
    engine: &FffEngine,
    query: &str,
    include: &[String],
    (offset, limit): (usize, usize),
) -> FffFindResult {
    let request = FffFindRequest {
        query: query.to_owned(),
        constraints: build_options(include).constraints,
        kind: "file".to_owned(),
        offset,
        limit,
    };
    find(engine, &request).unwrap()
}

fn format_path(directory: &TempDir) -> String {
    directory.path().display().to_string().replace('\\', "/")
}

#[test]
fn close_prevents_starting_an_index() {
    let directory = TempDir::new().unwrap();
    let engine = create_engine(&directory);
    engine.close().unwrap();

    assert!(engine.start().is_err());
}
