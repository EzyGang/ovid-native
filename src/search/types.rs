use ovid_native_core::{Cancellation, WorkCompletion};
use pyo3::prelude::*;

use crate::line_index::SourceRange;
use crate::python_boundary::{format_completion, native_tuples};

#[pyclass(frozen, name = "NativeGlobRequest")]
#[derive(Clone, Debug)]
pub(crate) struct GlobRequest {
    pub patterns: Vec<String>,
    pub include_hidden: bool,
    pub respect_gitignore: bool,
    pub exclude_directories: Vec<String>,
    pub file_type: String,
    pub order: String,
    pub limit: usize,
    pub max_scan_files: usize,
    pub timeout_seconds: f64,
    pub cancellation: Cancellation,
}

#[pyclass(frozen, name = "NativeGrepRequest")]
#[derive(Clone, Debug)]
pub(crate) struct GrepRequest {
    pub pattern: String,
    pub paths: Vec<String>,
    pub include_hidden: bool,
    pub respect_gitignore: bool,
    pub exclude_directories: Vec<String>,
    pub mode: String,
    pub case_sensitive: bool,
    pub multiline: bool,
    pub file_offset: usize,
    pub file_limit: usize,
    pub matches_per_file: usize,
    pub context_before: usize,
    pub context_after: usize,
    pub max_file_bytes: usize,
    pub large_file_mode: String,
    pub timeout_seconds: f64,
    pub max_scan_files: usize,
    pub max_grep_matches: usize,
    pub max_matches_per_file: usize,
    pub max_line_characters: usize,
    pub cancellation: Cancellation,
}

#[derive(Debug)]
pub(crate) struct GlobResult {
    pub matches: Vec<GlobMatch>,
    pub completion: WorkCompletion,
    pub scanned_entries: usize,
    pub skipped_entries: usize,
    pub truncated: bool,
}

#[derive(Debug)]
pub(crate) struct GlobMatch {
    pub path: String,
    pub file_type: &'static str,
    pub size: Option<u64>,
    pub modified_at: Option<f64>,
}

#[derive(Debug)]
pub(crate) struct GrepResult {
    pub files: Vec<GrepFileMatches>,
    pub pattern_engine: &'static str,
    pub interpreted_as_literal: bool,
    pub completion: WorkCompletion,
    pub files_searched: usize,
    pub files_with_matches: usize,
    pub files_with_matches_exact: bool,
    pub skipped_binary_files: usize,
    pub skipped_encoding_files: usize,
    pub skipped_large_files: usize,
    pub next_file_offset: Option<usize>,
    pub truncated: bool,
}

#[derive(Debug)]
pub(crate) struct GrepFileMatches {
    pub path: String,
    pub matches: Vec<GrepMatch>,
    pub total_matches: usize,
    pub matches_truncated: bool,
    pub total_matches_exact: bool,
    pub coverage: GrepCoverage,
}

#[derive(Debug, Eq, PartialEq)]
pub(crate) struct GrepCoverage {
    pub searched_bytes: u64,
    pub total_bytes: u64,
    pub complete: bool,
}

#[derive(Debug)]
pub(crate) struct GrepMatch {
    pub text: String,
    pub range: SourceRange,
    pub line_text: String,
    pub line_truncated: bool,
    pub matched_lines: Vec<GrepLine>,
    pub context_before: Vec<GrepLine>,
    pub context_after: Vec<GrepLine>,
}

#[derive(Debug, Eq, PartialEq)]
pub(crate) struct GrepLine {
    pub number: usize,
    pub text: String,
    pub truncated: bool,
}

native_tuples! {
    GlobResult {
        matches,
        completion => format_completion(completion),
        scanned_entries,
        skipped_entries,
        truncated,
    }
    GlobMatch { path, file_type, size, modified_at }
    GrepResult {
        files,
        pattern_engine,
        interpreted_as_literal,
        completion => format_completion(completion),
        files_searched,
        files_with_matches,
        files_with_matches_exact,
        skipped_binary_files,
        skipped_encoding_files,
        skipped_large_files,
        next_file_offset,
        truncated,
    }
    GrepFileMatches { path, matches, total_matches, matches_truncated, total_matches_exact, coverage }
    GrepCoverage { searched_bytes, total_bytes, complete }
    GrepMatch { text, range, line_text, line_truncated, matched_lines, context_before, context_after }
    GrepLine { number, text, truncated }
}
