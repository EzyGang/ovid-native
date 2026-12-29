use ovid_native_core::Cancellation;
use pyo3::prelude::*;

use crate::fff::FffError;
use crate::fff::engine::FffEngine;
use crate::fff::find::find;
use crate::fff::grep::{grep, grep_multiple};
use crate::fff::types::{
    FffConfig, FffConstraints, FffFindRequest, FffFindResult, FffGrepOptions, FffGrepRequest,
    FffGrepResult, FffIndexStatus, FffLimits, FffMultiGrepRequest,
};
use crate::fff::update::update_paths;
use crate::python_boundary::{NativeCancellation, python_errors, register_exports};
use crate::workspace::NativeWorkspace;

python_errors! {
    FffError;
    NativeFffConfigurationError: FffError::Configuration(message) => message,
    NativeFffPathError: FffError::Path(message) => message,
    NativeFffQueryError: FffError::Query(message) => message,
    NativeFffPatternError: FffError::Pattern(message) => message,
    NativeFffLimitError: FffError::Limit(message) => message,
    NativeFffIndexNotReadyError: FffError::IndexNotReady => "FFF index is not ready",
    NativeFffClosedError: FffError::Closed => "FFF engine is closed",
    NativeFffCancelledError: FffError::Cancelled => "FFF operation cancelled",
    NativeFffRuntimeError: FffError::Runtime(message) => message,
    NativeFffStartupError: FffError::Startup(message) => message,
}

type Constraints = (Vec<String>, Vec<String>, Option<String>);
type Pagination = (usize, usize, usize);
type ContentOptions = (usize, usize, u64, f64, bool);

#[pymethods]
impl FffConfig {
    #[new]
    fn new(
        watch: bool,
        enable_content_indexing: bool,
        enable_mmap_cache: bool,
        initial_scan_timeout_seconds: f64,
        search_timeout_seconds: f64,
    ) -> Self {
        Self {
            watch,
            enable_content_indexing,
            enable_mmap_cache,
            initial_scan_timeout_seconds,
            search_timeout_seconds,
        }
    }
}

#[pymethods]
impl FffLimits {
    #[new]
    #[allow(clippy::too_many_arguments)]
    fn new(
        max_results: usize,
        max_matches_per_file: usize,
        max_patterns: usize,
        max_pattern_characters: usize,
        max_query_characters: usize,
        max_file_bytes: u64,
        max_context_lines: usize,
        max_search_timeout_seconds: f64,
    ) -> Self {
        Self {
            max_results,
            max_matches_per_file,
            max_patterns,
            max_pattern_characters,
            max_query_characters,
            max_file_bytes,
            max_context_lines,
            max_search_timeout_seconds,
        }
    }
}

#[pymethods]
impl FffFindRequest {
    #[new]
    fn new(
        query: String,
        constraints: Constraints,
        kind: String,
        offset: usize,
        limit: usize,
    ) -> Self {
        Self {
            query,
            constraints: constraints.into(),
            kind,
            offset,
            limit,
        }
    }
}

#[pymethods]
impl FffGrepRequest {
    #[new]
    fn new(
        query: String,
        constraints: Constraints,
        matching: (String, bool),
        pagination: Pagination,
        content: ContentOptions,
    ) -> Self {
        let (mode, smart_case) = matching;
        Self {
            query,
            mode,
            options: build_grep_options(constraints, smart_case, pagination, content),
        }
    }
}

#[pymethods]
impl FffMultiGrepRequest {
    #[new]
    fn new(
        patterns: Vec<String>,
        constraints: Constraints,
        smart_case: bool,
        pagination: Pagination,
        content: ContentOptions,
    ) -> Self {
        Self {
            patterns,
            options: build_grep_options(constraints, smart_case, pagination, content),
        }
    }
}

impl From<Constraints> for FffConstraints {
    fn from((include, exclude, git_status): Constraints) -> Self {
        Self {
            include,
            exclude,
            git_status,
        }
    }
}

fn build_grep_options(
    constraints: Constraints,
    smart_case: bool,
    (file_offset, limit, matches_per_file): Pagination,
    content: ContentOptions,
) -> FffGrepOptions {
    let (context_before, context_after, max_file_bytes, timeout_seconds, classify_definitions) =
        content;
    FffGrepOptions {
        constraints: constraints.into(),
        smart_case,
        file_offset,
        limit,
        matches_per_file,
        context_before,
        context_after,
        max_file_bytes,
        timeout_seconds,
        classify_definitions,
    }
}

#[pyfunction]
fn create_fff_engine(
    workspace: &NativeWorkspace,
    config: &FffConfig,
    limits: &FffLimits,
) -> PyResult<FffEngine> {
    FffEngine::new(workspace.inner.clone(), config.clone(), limits.clone()).map_err(to_python_error)
}

#[pyfunction]
fn start_fff(py: Python<'_>, engine: &FffEngine) -> PyResult<FffIndexStatus> {
    py.detach(|| engine.start()).map_err(to_python_error)
}

#[pyfunction]
fn wait_fff_ready(
    py: Python<'_>,
    engine: &FffEngine,
    timeout_seconds: f64,
) -> PyResult<FffIndexStatus> {
    py.detach(|| engine.wait_ready(timeout_seconds))
        .map_err(to_python_error)
}

#[pyfunction]
fn get_fff_status(engine: &FffEngine) -> PyResult<FffIndexStatus> {
    engine.get_status().map_err(to_python_error)
}

#[pyfunction]
fn rescan_fff_index(py: Python<'_>, engine: &FffEngine) -> PyResult<FffIndexStatus> {
    py.detach(|| engine.rescan()).map_err(to_python_error)
}

#[pyfunction]
fn update_fff_paths(
    py: Python<'_>,
    engine: &FffEngine,
    changes: Vec<(String, bool)>,
) -> PyResult<bool> {
    py.detach(|| update_paths(engine, changes))
        .map_err(to_python_error)
}

#[pyfunction]
fn close_fff_engine(py: Python<'_>, engine: &FffEngine) -> PyResult<()> {
    py.detach(|| engine.close()).map_err(to_python_error)
}

#[pyfunction]
fn find_fff_paths(
    py: Python<'_>,
    engine: &FffEngine,
    request: &FffFindRequest,
) -> PyResult<FffFindResult> {
    py.detach(|| find(engine, request)).map_err(to_python_error)
}

#[pyfunction]
fn grep_fff(
    py: Python<'_>,
    engine: &FffEngine,
    request: &FffGrepRequest,
    cancellation: &NativeCancellation,
) -> PyResult<FffGrepResult> {
    run_grep(py, cancellation, |token| grep(engine, request, token))
}

#[pyfunction]
fn grep_fff_multiple(
    py: Python<'_>,
    engine: &FffEngine,
    request: &FffMultiGrepRequest,
    cancellation: &NativeCancellation,
) -> PyResult<FffGrepResult> {
    run_grep(py, cancellation, |token| {
        grep_multiple(engine, request, token)
    })
}

/// FFF returns a normal page when it stops early, so a cancelled search must discard the page.
fn run_grep<F>(
    py: Python<'_>,
    cancellation: &NativeCancellation,
    search: F,
) -> PyResult<FffGrepResult>
where
    F: FnOnce(&Cancellation) -> Result<FffGrepResult, FffError> + Send,
{
    let token = cancellation.token();
    py.detach(|| {
        if token.is_cancelled() {
            return Err(FffError::Cancelled);
        }
        let result = search(&token)?;
        if token.is_cancelled() {
            return Err(FffError::Cancelled);
        }
        Ok(result)
    })
    .map_err(to_python_error)
}

/// Returns the version of the `fff-search` pin in `Cargo.toml`. A Python test compares them.
#[pyfunction]
fn get_fff_version() -> &'static str {
    "0.11.0"
}

pub(crate) fn register(module: &Bound<'_, PyModule>) -> PyResult<()> {
    register_exports!(module,
        classes [FffEngine, FffConfig, FffLimits, FffFindRequest, FffGrepRequest, FffMultiGrepRequest],
        functions [create_fff_engine, start_fff, wait_fff_ready, get_fff_status, rescan_fff_index, update_fff_paths, close_fff_engine, find_fff_paths, grep_fff, grep_fff_multiple, get_fff_version]
    );
    add_exceptions(module)
}
