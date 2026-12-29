use pyo3::prelude::*;

use crate::python_boundary::native_tuples;

#[pyclass(frozen, name = "NativeFffConfig")]
#[derive(Clone, Debug)]
pub(crate) struct FffConfig {
    pub watch: bool,
    pub enable_content_indexing: bool,
    pub enable_mmap_cache: bool,
    pub initial_scan_timeout_seconds: f64,
    pub search_timeout_seconds: f64,
}

#[pyclass(frozen, name = "NativeFffLimits")]
#[derive(Clone, Debug)]
pub(crate) struct FffLimits {
    pub max_results: usize,
    pub max_matches_per_file: usize,
    pub max_patterns: usize,
    pub max_pattern_characters: usize,
    pub max_query_characters: usize,
    pub max_file_bytes: u64,
    pub max_context_lines: usize,
    pub max_search_timeout_seconds: f64,
}

#[derive(Clone, Debug, Default)]
pub(crate) struct FffConstraints {
    pub include: Vec<String>,
    pub exclude: Vec<String>,
    pub git_status: Option<String>,
}

#[pyclass(frozen, name = "NativeFffFindRequest")]
#[derive(Clone, Debug)]
pub(crate) struct FffFindRequest {
    pub query: String,
    pub constraints: FffConstraints,
    pub kind: String,
    pub offset: usize,
    pub limit: usize,
}

#[pyclass(frozen, name = "NativeFffGrepRequest")]
#[derive(Clone, Debug)]
pub(crate) struct FffGrepRequest {
    pub query: String,
    pub mode: String,
    pub options: FffGrepOptions,
}

#[pyclass(frozen, name = "NativeFffMultiGrepRequest")]
#[derive(Clone, Debug)]
pub(crate) struct FffMultiGrepRequest {
    pub patterns: Vec<String>,
    pub options: FffGrepOptions,
}

#[derive(Clone, Debug)]
pub(crate) struct FffGrepOptions {
    pub constraints: FffConstraints,
    pub smart_case: bool,
    pub file_offset: usize,
    pub limit: usize,
    pub matches_per_file: usize,
    pub context_before: usize,
    pub context_after: usize,
    pub max_file_bytes: u64,
    pub timeout_seconds: f64,
    pub classify_definitions: bool,
}

#[derive(Debug)]
pub(crate) struct FffIndexStatus {
    pub state: &'static str,
    pub indexed_files: usize,
    pub complete: bool,
    pub watch: bool,
    pub content_indexing: bool,
}

#[derive(Debug)]
pub(crate) struct FffFindResult {
    pub matches: Vec<FffPathMatch>,
    pub total_matches: usize,
    pub next_offset: Option<usize>,
    pub index_complete: bool,
}

#[derive(Debug)]
pub(crate) struct FffPathMatch {
    pub path: String,
    pub file_type: &'static str,
    pub exact_match: bool,
    pub size: Option<u64>,
    pub modified_at: Option<u64>,
    pub git_status: &'static str,
}

#[derive(Debug)]
pub(crate) struct FffGrepResult {
    pub matches: Vec<FffGrepMatch>,
    pub mode: &'static str,
    pub fallback_from: Option<&'static str>,
    pub approximate: bool,
    pub completion: &'static str,
    pub total_files: usize,
    pub filtered_files: usize,
    pub files_searched: usize,
    pub files_with_matches: usize,
    pub next_file_offset: Option<usize>,
    pub index_complete: bool,
}

#[derive(Debug)]
pub(crate) struct FffGrepMatch {
    pub path: String,
    pub line_number: usize,
    pub column: usize,
    pub byte_offset: u64,
    pub line_text: String,
    pub ranges: Vec<(usize, usize)>,
    pub context_before: Vec<(usize, String)>,
    pub context_after: Vec<(usize, String)>,
    pub approximate: bool,
    pub is_definition: bool,
    pub git_status: &'static str,
}

native_tuples! {
    FffIndexStatus { state, indexed_files, complete, watch, content_indexing }
    FffFindResult { matches, total_matches, next_offset, index_complete }
    FffPathMatch { path, file_type, exact_match, size, modified_at, git_status }
    FffGrepResult {
        matches,
        mode,
        fallback_from,
        approximate,
        completion,
        total_files,
        filtered_files,
        files_searched,
        files_with_matches,
        next_file_offset,
        index_complete,
    }
    FffGrepMatch {
        path,
        line_number,
        column,
        byte_offset,
        line_text,
        ranges,
        context_before,
        context_after,
        approximate,
        is_definition,
        git_status,
    }
}
