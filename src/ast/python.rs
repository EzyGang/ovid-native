use pyo3::prelude::*;

use crate::ast::AstError;
use crate::ast::language::{LanguageInfo, list_supported_languages};
use crate::ast::rewrite::{apply, preview};
use crate::ast::search::search;
use crate::ast::types::{
    ApplyResult, Limits, PreviewResult, RewriteComputation, RewriteRequest, ScanOptions,
    SearchRequest, SearchResult, SourceScope,
};
use crate::python_boundary::{NativeCancellation, python_errors, register_exports};
use crate::workspace::NativeWorkspace;

python_errors! {
    AstError;
    NativeAstConfigurationError: AstError::Configuration(message) => message,
    NativeAstPathError: AstError::Path(message) => message,
    NativeAstLanguageError: AstError::Language(message) => message,
    NativeAstPatternError: AstError::Pattern(message) => message,
    NativeAstLimitError: AstError::Limit(message) => message,
    NativeAstProposalStaleError: AstError::Stale(message) => message,
    NativeAstWriteError: AstError::Write(message) => message,
    NativeAstCancelledError: AstError::Cancelled => "AST operation cancelled",
}

#[pymethods]
impl Limits {
    #[new]
    fn new(
        max_matches: usize,
        max_files: usize,
        max_file_bytes: usize,
        max_replacements: usize,
        max_changed_files: usize,
    ) -> Self {
        Self {
            max_matches,
            max_files,
            max_file_bytes,
            max_replacements,
            max_changed_files,
        }
    }
}

#[pymethods]
impl ScanOptions {
    #[new]
    fn new(
        paths: Vec<String>,
        include_hidden: bool,
        respect_gitignore: bool,
        exclude_directories: Vec<String>,
    ) -> Self {
        Self {
            paths,
            include_hidden,
            respect_gitignore,
            exclude_directories,
        }
    }
}

#[pymethods]
impl SearchRequest {
    #[new]
    fn new(
        pattern: String,
        scan: &ScanOptions,
        language: Option<String>,
        strictness: String,
        options: (usize, usize, bool),
        limits: &Limits,
        cancellation: &NativeCancellation,
    ) -> Self {
        let (offset, limit, include_captures) = options;
        Self {
            pattern,
            scope: build_source_scope(scan, language, strictness, limits, cancellation),
            offset,
            limit,
            include_captures,
        }
    }
}

#[pymethods]
impl RewriteRequest {
    #[new]
    fn new(
        operations: Vec<(String, String)>,
        scan: &ScanOptions,
        language: Option<String>,
        strictness: String,
        limits: &Limits,
        cancellation: &NativeCancellation,
    ) -> Self {
        Self {
            operations,
            scope: build_source_scope(scan, language, strictness, limits, cancellation),
        }
    }
}

fn build_source_scope(
    scan: &ScanOptions,
    language: Option<String>,
    strictness: String,
    limits: &Limits,
    cancellation: &NativeCancellation,
) -> SourceScope {
    SourceScope {
        scan: scan.clone(),
        language,
        strictness,
        limits: *limits,
        cancellation: cancellation.token(),
    }
}

#[pyfunction]
fn list_ast_supported_languages() -> Vec<LanguageInfo> {
    list_supported_languages()
}

/// Returns the version of the `ast-grep-core` pin in `Cargo.toml`. A Python test compares them.
#[pyfunction]
fn get_ast_grep_version() -> &'static str {
    "0.51.4"
}

#[pyfunction]
fn search_ast(
    py: Python<'_>,
    workspace: &NativeWorkspace,
    request: &SearchRequest,
) -> PyResult<SearchResult> {
    py.detach(|| {
        workspace.inner.ensure_open()?;
        search(workspace.inner.root(), request)
    })
    .map_err(to_python_error)
}

#[pyfunction]
fn preview_ast_rewrite(
    py: Python<'_>,
    workspace: &NativeWorkspace,
    request: &RewriteRequest,
) -> PyResult<PreviewResult> {
    py.detach(|| {
        workspace.inner.ensure_open()?;
        preview(workspace.inner.root(), request)
    })
    .map_err(to_python_error)
}

#[pyfunction]
fn apply_ast_rewrite(
    py: Python<'_>,
    workspace: &NativeWorkspace,
    computation: &RewriteComputation,
    cancellation: &NativeCancellation,
) -> PyResult<ApplyResult> {
    py.detach(|| {
        let workspace = &workspace.inner;
        let _coordinator = workspace.acquire_write_guard()?;
        let result = apply(workspace.root(), computation, &cancellation.token())?;
        for file in &result.files {
            workspace.mark_file_changed(&file.path)?;
        }
        Ok(result)
    })
    .map_err(to_python_error)
}

pub(crate) fn register(module: &Bound<'_, PyModule>) -> PyResult<()> {
    register_exports!(module,
        classes [Limits, ScanOptions, SearchRequest, RewriteRequest, RewriteComputation],
        functions [list_ast_supported_languages, get_ast_grep_version, search_ast, preview_ast_rewrite, apply_ast_rewrite]
    );
    add_exceptions(module)
}
