use std::borrow::Cow;
use std::time::{Duration, UNIX_EPOCH};

use ovid_native_core::{
    MetadataLevel, ScanFileKind, ScanOrder, ScanRequest, WorkCompletion, WorkControl, Workspace,
    WorkspaceFileType,
};

use crate::search::SearchError;
use crate::search::types::{GlobMatch, GlobRequest, GlobResult};

pub(crate) fn glob(
    workspace: &Workspace,
    request: &GlobRequest,
) -> Result<GlobResult, SearchError> {
    let file_kind = match request.file_type.as_str() {
        "file" => ScanFileKind::Files,
        "directory" => ScanFileKind::Directories,
        "any" => ScanFileKind::FilesAndDirectories,
        value => {
            return Err(SearchError::Configuration(format!(
                "invalid glob file type: {value}"
            )));
        }
    };
    let (metadata, scan_order) = match request.order.as_str() {
        "path" => (MetadataLevel::Minimal, ScanOrder::Path),
        "modified_desc" => (MetadataLevel::Full, ScanOrder::Unordered),
        value => {
            return Err(SearchError::Configuration(format!(
                "invalid glob order: {value}"
            )));
        }
    };
    let control = WorkControl::new(
        request.cancellation.clone(),
        Some(Duration::from_secs_f64(request.timeout_seconds)),
    );
    let scan = workspace.scan(
        &ScanRequest {
            selections: request
                .patterns
                .iter()
                .map(|pattern| workspace.strip_root(pattern).map(Cow::into_owned))
                .collect::<Result<_, _>>()?,
            include_hidden: request.include_hidden,
            respect_gitignore: request.respect_gitignore,
            exclude_directories: request.exclude_directories.clone(),
            file_kind,
            metadata,
            order: scan_order,
            max_files: request.max_scan_files,
        },
        &control,
    )?;
    let mut entries = scan.entries;
    if request.order == "modified_desc" {
        entries.sort_by(|left, right| {
            right
                .modified
                .cmp(&left.modified)
                .then(left.relative.cmp(&right.relative))
        });
    }
    let truncated = entries.len() > request.limit || scan.completion != WorkCompletion::Complete;
    entries.truncate(request.limit);
    let matches = entries
        .into_iter()
        .map(|entry| {
            let (path, file_type) = match entry.file_type {
                WorkspaceFileType::File => (entry.relative, "file"),
                WorkspaceFileType::Directory => (format!("{}/", entry.relative), "directory"),
            };
            let modified_at = entry
                .modified
                .and_then(|value| value.duration_since(UNIX_EPOCH).ok())
                .map(|value| value.as_secs_f64());

            GlobMatch {
                path,
                file_type,
                size: entry.size,
                modified_at,
            }
        })
        .collect();

    Ok(GlobResult {
        matches,
        completion: scan.completion,
        scanned_entries: scan.scanned_entries,
        skipped_entries: scan.skipped_entries,
        truncated,
    })
}
