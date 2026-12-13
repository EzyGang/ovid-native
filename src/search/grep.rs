use std::time::Duration;

use ovid_native_core::{
    MetadataLevel, ScanFileKind, ScanOrder, ScanRequest, WorkCompletion, WorkControl, Workspace,
};

use crate::search::{
    SearchError,
    glob::format_completion,
    grep_file::{FileSearch, Outcome},
    grep_matcher::{CompiledPattern, compile_pattern},
    grep_stream::search_stream,
    types::{GrepRequest, NativeGrepFileMatches, NativeGrepResult},
};

#[derive(Default)]
pub(crate) struct SearchPage {
    files: Vec<NativeGrepFileMatches>,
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
    request: GrepRequest,
) -> Result<NativeGrepResult, SearchError> {
    validate_request(&request)?;
    let compiled = compile_pattern(&request)?;
    let control = WorkControl::new(
        request.cancellation.clone(),
        Some(Duration::from_secs_f64(request.timeout_seconds)),
    );
    let scan = ScanRequest {
        selections: request.paths.clone(),
        include_hidden: request.include_hidden,
        respect_gitignore: request.respect_gitignore,
        exclude_directories: request.exclude_directories.clone(),
        file_kind: ScanFileKind::Files,
        metadata: MetadataLevel::Minimal,
        order: ScanOrder::Path,
        max_files: request.max_scan_files,
    };

    let (page, operation_completion) = search_stream(
        |visit| workspace.scan_each(&scan, &control, visit),
        &request,
        &compiled.matcher,
        &control,
    )?;
    Ok(page.finish(&request, &compiled, operation_completion))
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
        if file.1.is_empty() && file.2 == 0 {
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
        if file.1.len() > available {
            file.1.truncate(available);
            file.3 = true;
            self.stopped_early = true;
        }
        self.retained_matches += file.1.len();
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
    ) -> NativeGrepResult {
        let incomplete = self.stopped_early || operation_completion != WorkCompletion::Complete;
        let truncated = incomplete || self.files.iter().any(|file| file.3 || !file.4 || !file.5.2);
        let next_file_offset = incomplete.then(|| request.file_offset + self.files.len());
        (
            self.files,
            compiled.engine.to_owned(),
            compiled.interpreted_as_literal,
            format_completion(operation_completion).to_owned(),
            self.files_searched,
            self.files_with_matches,
            !incomplete,
            self.skipped_binary_files,
            self.skipped_encoding_files,
            self.skipped_large_files,
            next_file_offset,
            truncated,
        )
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
