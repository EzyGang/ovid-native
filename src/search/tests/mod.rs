use std::fs;

use ovid_native_core::{Cancellation, WorkCompletion, Workspace};
use tempfile::TempDir;

use crate::line_index::SourcePosition;
use crate::search::SearchError;
use crate::search::glob::glob;
use crate::search::grep::grep;
use crate::search::types::{GlobRequest, GrepCoverage, GrepLine, GrepRequest};

mod grep;
mod grep_stream;

fn create_workspace() -> (TempDir, Workspace) {
    let root = tempfile::tempdir().expect("temporary workspace");
    fs::write(
        root.path().join("a.txt"),
        "zero\nneedle one\nafter\nneedle two\n",
    )
    .expect("write a");
    fs::write(root.path().join("b.txt"), "needle three\n").expect("write b");
    let workspace = Workspace::new(&root.path().to_string_lossy(), None).expect("workspace");
    (root, workspace)
}

pub(super) fn build_grep_request(pattern: &str) -> GrepRequest {
    GrepRequest {
        pattern: pattern.to_owned(),
        paths: vec![".".to_owned()],
        include_hidden: false,
        respect_gitignore: true,
        exclude_directories: vec!["node_modules".to_owned()],
        mode: "regex".to_owned(),
        case_sensitive: true,
        multiline: false,
        file_offset: 0,
        file_limit: 20,
        matches_per_file: 20,
        context_before: 0,
        context_after: 0,
        max_file_bytes: 4 * 1024 * 1024,
        large_file_mode: "prefix".to_owned(),
        timeout_seconds: 30.0,
        max_scan_files: 10_000,
        max_grep_matches: 5_000,
        max_matches_per_file: 200,
        max_line_characters: 2_000,
        cancellation: Cancellation::new(),
    }
}

fn build_glob_request(patterns: &[&str]) -> GlobRequest {
    GlobRequest {
        patterns: patterns.iter().map(|value| (*value).to_owned()).collect(),
        include_hidden: false,
        respect_gitignore: true,
        exclude_directories: vec!["node_modules".to_owned()],
        file_type: "any".to_owned(),
        order: "path".to_owned(),
        limit: 200,
        max_scan_files: 10_000,
        timeout_seconds: 5.0,
        cancellation: Cancellation::new(),
    }
}

fn build_line(number: usize, text: &str) -> GrepLine {
    GrepLine {
        number,
        text: text.to_owned(),
        truncated: false,
    }
}

#[test]
fn glob_discovers_files_directories_and_deduplicates_selections() {
    let (root, workspace) = create_workspace();
    fs::create_dir(root.path().join("src")).expect("src directory");
    fs::write(root.path().join("src/lib.rs"), "fn main() {}\n").expect("source");

    let result = glob(&workspace, &build_glob_request(&["src", "src/**/*.rs"])).expect("glob");
    let paths = result
        .matches
        .iter()
        .map(|matched| matched.path.as_str())
        .collect::<Vec<_>>();

    assert_eq!(paths, ["src/", "src/lib.rs"]);
    assert_eq!(result.completion, WorkCompletion::Complete);
    assert!(!result.truncated);
}

#[test]
fn glob_respects_ignore_hidden_and_result_limits() {
    let (root, workspace) = create_workspace();
    fs::write(root.path().join(".gitignore"), "ignored.txt\n").expect("ignore file");
    fs::write(root.path().join("ignored.txt"), "ignored\n").expect("ignored content");
    fs::write(root.path().join(".hidden.txt"), "hidden\n").expect("hidden content");
    let mut request = build_glob_request(&["."]);
    request.limit = 1;

    let result = glob(&workspace, &request).expect("glob");

    assert_eq!(result.matches.len(), 1);
    assert!(result.truncated);
    assert!(
        result
            .matches
            .iter()
            .all(|matched| !matched.path.contains("ignored") && !matched.path.contains("hidden"))
    );
}

#[test]
fn grep_reports_positions_context_and_per_file_truncation() {
    let (_root, workspace) = create_workspace();
    let mut request = build_grep_request("needle");
    request.paths = vec!["a.txt".to_owned()];
    request.matches_per_file = 1;
    request.context_before = 1;
    request.context_after = 1;

    let result = grep(&workspace, &request).expect("grep");
    let file = &result.files[0];
    let matched = &file.matches[0];

    assert_eq!(matched.text, "needle");
    assert_eq!(
        matched.range.start,
        SourcePosition {
            line: 2,
            column: 1,
            byte_offset: 5,
        }
    );
    assert_eq!(matched.matched_lines, [build_line(2, "needle one")]);
    assert_eq!(matched.context_before, [build_line(1, "zero")]);
    assert_eq!(matched.context_after, [build_line(3, "after")]);
    assert_eq!(file.total_matches, 2);
    assert!(file.matches_truncated);
    assert!(file.total_matches_exact);
}

#[test]
fn grep_returns_every_line_of_a_case_insensitive_multiline_match() {
    let (_root, workspace) = create_workspace();
    let mut request = build_grep_request("NEEDLE one.*needle TWO");
    request.paths = vec!["a.txt".to_owned()];
    request.case_sensitive = false;
    request.multiline = true;

    let result = grep(&workspace, &request).expect("grep");
    let matched = &result.files[0].matches[0];

    assert_eq!(matched.text, "needle one\nafter\nneedle two");
    assert_eq!(
        matched.matched_lines,
        [
            build_line(2, "needle one"),
            build_line(3, "after"),
            build_line(4, "needle two"),
        ]
    );
}

#[test]
fn grep_rejects_invalid_strict_regex() {
    let (_root, workspace) = create_workspace();

    let error = grep(&workspace, &build_grep_request("(")).expect_err("invalid regex");

    assert!(matches!(error, SearchError::Pattern(_)));
}

#[test]
fn grep_paginates_matching_files_and_bounds_hot_files() {
    let (_root, workspace) = create_workspace();
    let mut request = build_grep_request("needle");
    request.file_limit = 1;
    request.matches_per_file = 1;

    let first = grep(&workspace, &request).expect("first page");
    request.file_offset = 1;
    let second = grep(&workspace, &request).expect("second page");

    assert_eq!(first.files[0].path, "a.txt");
    assert_eq!(first.next_file_offset, Some(1));
    assert!(first.truncated);
    assert_eq!(second.files[0].path, "b.txt");
}

#[test]
fn grep_reports_binary_encoding_and_large_file_coverage() {
    let (root, workspace) = create_workspace();
    fs::write(root.path().join("binary.bin"), b"nee\0dle").expect("binary");
    fs::write(root.path().join("encoding.txt"), b"nee\xFFdle").expect("encoding");
    fs::write(root.path().join("large.txt"), "needle trailing data").expect("large");
    fs::write(root.path().join("unicode.txt"), "needleé").expect("unicode");
    let mut request = build_grep_request("needle");
    request.max_file_bytes = 6;

    let result = grep(&workspace, &request).expect("grep");
    request.paths = vec!["unicode.txt".to_owned()];
    request.max_file_bytes = 7;
    let unicode = grep(&workspace, &request).expect("Unicode prefix");

    let large = result
        .files
        .iter()
        .find(|file| file.path == "large.txt")
        .expect("large match");
    assert_eq!(result.skipped_binary_files, 1);
    assert_eq!(result.skipped_encoding_files, 1);
    assert_eq!(
        large.coverage,
        GrepCoverage {
            searched_bytes: 6,
            total_bytes: 20,
            complete: false,
        }
    );
    assert!(result.truncated);
    assert_eq!(unicode.skipped_encoding_files, 0);
    assert_eq!(
        unicode.files[0].coverage,
        GrepCoverage {
            searched_bytes: 6,
            total_bytes: 8,
            complete: false,
        }
    );
}
