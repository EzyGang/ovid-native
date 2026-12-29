use std::path::PathBuf;

use ovid_native_core::Cancellation;
use pyo3::prelude::*;

use crate::line_index::SourceRange;
use crate::python_boundary::native_tuples;

#[pyclass(frozen, name = "NativeAstLimits")]
#[derive(Clone, Copy)]
pub(crate) struct Limits {
    pub max_matches: usize,
    pub max_files: usize,
    pub max_file_bytes: usize,
    pub max_replacements: usize,
    pub max_changed_files: usize,
}

#[pyclass(frozen, name = "NativeAstScanOptions")]
#[derive(Clone)]
pub(crate) struct ScanOptions {
    pub paths: Vec<String>,
    pub include_hidden: bool,
    pub respect_gitignore: bool,
    pub exclude_directories: Vec<String>,
}

#[derive(Clone)]
pub(crate) struct SourceScope {
    pub scan: ScanOptions,
    pub language: Option<String>,
    pub strictness: String,
    pub limits: Limits,
    pub cancellation: Cancellation,
}

#[pyclass(frozen, name = "NativeAstSearchRequest")]
#[derive(Clone)]
pub(crate) struct SearchRequest {
    pub pattern: String,
    pub scope: SourceScope,
    pub offset: usize,
    pub limit: usize,
    pub include_captures: bool,
}

#[pyclass(frozen, name = "NativeAstRewriteRequest")]
#[derive(Clone)]
pub(crate) struct RewriteRequest {
    pub operations: Vec<(String, String)>,
    pub scope: SourceScope,
}

pub(crate) struct SearchResult {
    pub matches: Vec<Match>,
    pub total_matches: usize,
    pub files_searched: usize,
    pub files_with_matches: usize,
    pub unsupported_files: usize,
    pub truncated: bool,
    pub issues: Vec<Issue>,
}

pub(crate) struct Match {
    pub path: String,
    pub language: &'static str,
    pub text: String,
    pub range: SourceRange,
    pub captures: Vec<Capture>,
    pub source_lines: Vec<(usize, String)>,
}

pub(crate) struct Capture {
    pub name: String,
    pub text: String,
    pub range: Option<SourceRange>,
}

pub(crate) struct Issue {
    pub path: Option<String>,
    pub language: Option<&'static str>,
    pub kind: &'static str,
    pub message: String,
}

pub(crate) struct PreviewResult {
    pub computation: RewriteComputation,
    pub changes: Vec<Change>,
    pub files: Vec<FileChange>,
    pub total_replacements: usize,
    pub files_searched: usize,
    pub issues: Vec<Issue>,
}

pub(crate) struct ApplyResult {
    pub files: Vec<FileChange>,
    pub total_replacements: usize,
}

pub(crate) struct Change {
    pub path: String,
    pub language: &'static str,
    pub before: String,
    pub after: String,
    pub range: SourceRange,
}

pub(crate) struct FileChange {
    pub path: String,
    pub original_sha256: String,
    pub updated_sha256: String,
    pub replacements: usize,
}

native_tuples! {
    SearchResult {
        matches,
        total_matches,
        files_searched,
        files_with_matches,
        unsupported_files,
        truncated,
        issues,
    }
    Match { path, language, text, range, captures, source_lines }
    Capture { name, text, range }
    Issue { path, language, kind, message }
    PreviewResult { computation, changes, files, total_replacements, files_searched, issues }
    ApplyResult { files, total_replacements }
    Change { path, language, before, after, range }
    FileChange { path, original_sha256, updated_sha256, replacements }
}

/// The new content of each file of one rewrite proposal. Python keeps it until the apply.
#[pyclass(frozen, name = "NativeAstRewriteComputation")]
pub(crate) struct RewriteComputation {
    pub root: PathBuf,
    pub files: Vec<FileComputation>,
    pub total_replacements: usize,
}

pub(crate) struct FileComputation {
    pub path: String,
    pub original_sha256: String,
    pub normalized_original_sha256: String,
    pub updated_sha256: String,
    pub updated: String,
    pub replacements: usize,
}

#[pymethods]
impl RewriteComputation {
    fn list_files(&self) -> Vec<(&str, &str, &str, usize)> {
        self.files
            .iter()
            .map(|file| {
                (
                    file.path.as_str(),
                    file.normalized_original_sha256.as_str(),
                    file.updated.as_str(),
                    file.replacements,
                )
            })
            .collect()
    }
}

impl RewriteComputation {
    pub(crate) fn list_changes(&self) -> Vec<FileChange> {
        self.files
            .iter()
            .map(|file| FileChange {
                path: file.path.clone(),
                original_sha256: file.original_sha256.clone(),
                updated_sha256: file.updated_sha256.clone(),
                replacements: file.replacements,
            })
            .collect()
    }
}
