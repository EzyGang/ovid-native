use std::path::PathBuf;

use pyo3::prelude::*;

use crate::python_boundary::{NativeCancellation, python_errors, register_exports};
use crate::search::SearchError;
use crate::search::glob::glob;
use crate::search::grep::{grep, grep_files};
use crate::search::types::{GlobRequest, GlobResult, GrepRequest, GrepResult};
use crate::workspace::NativeWorkspace;

python_errors! {
    SearchError;
    NativeSearchConfigurationError: SearchError::Configuration(message) => message,
    NativeSearchPathError: SearchError::Path(message) => message,
    NativeSearchPatternError: SearchError::Pattern(message) => message,
    NativeSearchLimitError: SearchError::Limit(message) => message,
    NativeSearchCancelledError: SearchError::Cancelled => "search operation cancelled",
    NativeSearchReadError: SearchError::Read(message) => message,
}

#[pymethods]
impl GlobRequest {
    #[new]
    fn new(
        patterns: Vec<String>,
        scan_flags: (bool, bool, Vec<String>),
        options: (String, String, usize, usize, f64),
        cancellation: &NativeCancellation,
    ) -> Self {
        let (include_hidden, respect_gitignore, exclude_directories) = scan_flags;
        let (file_type, order, limit, max_scan_files, timeout_seconds) = options;
        Self {
            patterns,
            include_hidden,
            respect_gitignore,
            exclude_directories,
            file_type,
            order,
            limit,
            max_scan_files,
            timeout_seconds,
            cancellation: cancellation.token(),
        }
    }
}

#[pymethods]
impl GrepRequest {
    #[new]
    fn new(
        pattern: String,
        scan: (Vec<String>, bool, bool, Vec<String>),
        matching: (String, bool, bool),
        pagination: (usize, usize, usize),
        content: (usize, usize, usize, String, f64),
        limits: (usize, usize, usize, usize),
        cancellation: &NativeCancellation,
    ) -> Self {
        let (paths, include_hidden, respect_gitignore, exclude_directories) = scan;
        let (mode, case_sensitive, multiline) = matching;
        let (file_offset, file_limit, matches_per_file) = pagination;
        let (context_before, context_after, max_file_bytes, large_file_mode, timeout_seconds) =
            content;
        let (max_scan_files, max_grep_matches, max_matches_per_file, max_line_characters) = limits;
        Self {
            pattern,
            paths,
            include_hidden,
            respect_gitignore,
            exclude_directories,
            mode,
            case_sensitive,
            multiline,
            file_offset,
            file_limit,
            matches_per_file,
            context_before,
            context_after,
            max_file_bytes,
            large_file_mode,
            timeout_seconds,
            max_scan_files,
            max_grep_matches,
            max_matches_per_file,
            max_line_characters,
            cancellation: cancellation.token(),
        }
    }
}

#[pyfunction]
fn search_glob(
    py: Python<'_>,
    workspace: &NativeWorkspace,
    request: &GlobRequest,
) -> PyResult<GlobResult> {
    py.detach(|| glob(&workspace.inner, request))
        .map_err(to_python_error)
}

#[pyfunction]
fn search_grep(
    py: Python<'_>,
    workspace: &NativeWorkspace,
    request: &GrepRequest,
) -> PyResult<GrepResult> {
    py.detach(|| grep(&workspace.inner, request))
        .map_err(to_python_error)
}

#[pyfunction]
fn search_grep_files(
    py: Python<'_>,
    files: Vec<(PathBuf, String)>,
    request: &GrepRequest,
) -> PyResult<GrepResult> {
    py.detach(|| grep_files(&files, request))
        .map_err(to_python_error)
}

pub(crate) fn register(module: &Bound<'_, PyModule>) -> PyResult<()> {
    register_exports!(module,
        classes [GlobRequest, GrepRequest],
        functions [search_glob, search_grep, search_grep_files]
    );
    add_exceptions(module)
}
