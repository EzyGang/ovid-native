use std::borrow::Cow;
use std::ops::ControlFlow;
use std::path::PathBuf;
use std::time::Duration;

use ovid_native_core::{
    MetadataLevel, ScanFileKind, ScanOrder, ScanRequest, ScanSummary, WorkCompletion, WorkControl,
    Workspace, WorkspaceEntry, WorkspaceError, WorkspaceFileType,
};

use crate::search::{
    SearchError,
    grep_file::{FileSearch, Outcome},
    grep_matcher::{CompiledPattern, compile_pattern},
    grep_stream::search_stream,
    types::{GrepFileMatches, GrepRequest, GrepResult},
};

#[derive(Default)]
pub(crate) struct SearchPage {
    files: Vec<GrepFileMatches>,
    files_searched: usize,
    files_with_matches: usize,
    skipped_binary_files: usize,
    skipped_encoding_files: usize,
    skipped_large_files: usize,
    retained_matches: usize,
    stopped_early: bool,
}

pub(crate) fn grep(
    workspace: &Workspace,
    request: &GrepRequest,
) -> Result<GrepResult, SearchError> {
    let scan = ScanRequest {
        selections: request
            .paths
            .iter()
            .map(|path| workspace.strip_root(path).map(Cow::into_owned))
            .collect::<Result<_, _>>()?,
        include_hidden: request.include_hidden,
        respect_gitignore: request.respect_gitignore,
        exclude_directories: request.exclude_directories.clone(),
        file_kind: ScanFileKind::Files,
        metadata: MetadataLevel::Minimal,
        order: ScanOrder::Path,
        max_files: request.max_scan_files,
    };

    search_walk(request, |visit, control| {
        workspace.scan_each(&scan, control, visit)
    })
}

/// Searches the given files in order and reports each file under its label.
///
/// The files can be outside every workspace. The request ignores its path selections and scan
/// options.
pub(crate) fn grep_files(
    files: &[(PathBuf, String)],
    request: &GrepRequest,
) -> Result<GrepResult, SearchError> {
    search_walk(request, |visit, _control| {
        for (path, label) in files {
            let entry = WorkspaceEntry {
                path: path.clone(),
                relative: label.clone(),
                file_type: WorkspaceFileType::File,
                size: None,
                modified: None,
            };
            if visit(entry).is_break() {
                return Ok(ControlFlow::Break(()));
            }
        }
        Ok(ControlFlow::Continue(ScanSummary {
            scanned_entries: files.len(),
            skipped_entries: 0,
            completion: WorkCompletion::Complete,
        }))
    })
}

/// Searches the entries that `walk` sends to its visitor and returns one result page.
///
/// The walk receives the visitor and the control of the request. The page keeps the order of the
/// entries, and each entry keeps its `relative` label.
pub(crate) fn search_walk<W>(request: &GrepRequest, walk: W) -> Result<GrepResult, SearchError>
where
    W: FnOnce(
            &mut dyn FnMut(WorkspaceEntry) -> ControlFlow<()>,
            &WorkControl,
        ) -> Result<ControlFlow<(), ScanSummary>, WorkspaceError>
        + Send,
{
    validate_request(request)?;
    let compiled = compile_pattern(request)?;
    let control = WorkControl::new(
        request.cancellation.clone(),
        Some(Duration::from_secs_f64(request.timeout_seconds)),
    );

    let (page, operation_completion) = search_stream(
        |visit| walk(visit, &control),
        request,
        &compiled.matcher,
        &control,
    )?;
    Ok(page.finish(request, &compiled, operation_completion))
}

impl SearchPage {
    /// Applies the outcome of the next entry in path order.
    ///
    /// Returns the completion of the search when the page stops.
    pub(crate) fn apply(
        &mut self,
        outcome: Outcome,
        request: &GrepRequest,
    ) -> Result<Option<WorkCompletion>, SearchError> {
        match outcome {
            Outcome::Searched(searched) => {
                Ok((!self.collect(searched, request)).then_some(WorkCompletion::Complete))
            }
            Outcome::LargeSkipped => {
                self.skipped_large_files += 1;
                Ok(None)
            }
            Outcome::Deadline => {
                self.stopped_early = true;
                Ok(Some(WorkCompletion::DeadlineReached))
            }
            Outcome::Failed(error) => Err(error),
        }
    }

    fn collect(&mut self, searched: FileSearch, request: &GrepRequest) -> bool {
        let mut file = match searched {
            FileSearch::Binary => {
                self.skipped_binary_files += 1;
                return true;
            }
            FileSearch::Encoding => {
                self.skipped_encoding_files += 1;
                return true;
            }
            FileSearch::Searched(file) => file,
        };
        self.files_searched += 1;
        if file.total_matches == 0 {
            return true;
        }
        self.files_with_matches += 1;
        if self.files_with_matches <= request.file_offset {
            return true;
        }
        if self.files.len() == request.file_limit {
            self.stopped_early = true;
            return false;
        }
        let available = request
            .max_grep_matches
            .saturating_sub(self.retained_matches);
        if file.matches.len() > available {
            file.matches.truncate(available);
            file.matches_truncated = true;
            self.stopped_early = true;
        }
        self.retained_matches += file.matches.len();
        self.files.push(file);
        if self.retained_matches == request.max_grep_matches {
            self.stopped_early = true;
            return false;
        }
        true
    }

    pub(crate) fn finish(
        self,
        request: &GrepRequest,
        compiled: &CompiledPattern,
        operation_completion: WorkCompletion,
    ) -> GrepResult {
        let incomplete = self.stopped_early || operation_completion != WorkCompletion::Complete;
        let has_partial_file = self.files.iter().any(|file| {
            file.matches_truncated || !file.total_matches_exact || !file.coverage.complete
        });
        let next_file_offset = incomplete.then(|| request.file_offset + self.files.len());
        GrepResult {
            files: self.files,
            pattern_engine: compiled.engine,
            interpreted_as_literal: compiled.interpreted_as_literal,
            completion: operation_completion,
            files_searched: self.files_searched,
            files_with_matches: self.files_with_matches,
            files_with_matches_exact: !incomplete,
            skipped_binary_files: self.skipped_binary_files,
            skipped_encoding_files: self.skipped_encoding_files,
            skipped_large_files: self.skipped_large_files,
            next_file_offset,
            truncated: incomplete || has_partial_file,
        }
    }
}

fn validate_request(request: &GrepRequest) -> Result<(), SearchError> {
    if request.pattern.contains('\0') {
        return Err(SearchError::Pattern(
            "grep pattern must contain no NUL bytes".to_owned(),
        ));
    }
    if !matches!(request.mode.as_str(), "regex" | "literal" | "auto") {
        return Err(SearchError::Configuration(format!(
            "invalid grep pattern mode: {}",
            request.mode
        )));
    }
    if !matches!(request.large_file_mode.as_str(), "skip" | "prefix") {
        return Err(SearchError::Configuration(format!(
            "invalid large-file mode: {}",
            request.large_file_mode
        )));
    }

    Ok(())
}
