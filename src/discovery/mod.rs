mod filesystem;
mod python;
#[cfg(test)]
mod tests;
mod types;

use std::collections::HashSet;
use std::fs;
use std::path::{Path, PathBuf};

use ignore::{DirEntry, WalkBuilder};
use ovid_native_core::{WorkCompletion, WorkControl, WorkStopped};

use pyo3::prelude::*;

pub(crate) use filesystem::{find_ancestor_entry, read_text_files};
pub(crate) use types::{DiscoveryError, NamedFileRequest, NamedFileResult};
use types::{MAX_DEPTH, MAX_RESULTS, validate_entry_name};

pub(crate) fn register_module(module: &Bound<'_, PyModule>) -> PyResult<()> {
    python::register(module)
}

pub(crate) fn discover_named_files(
    root: &Path,
    request: &NamedFileRequest,
    control: &WorkControl,
) -> Result<NamedFileResult, DiscoveryError> {
    validate_request(request)?;
    let excluded = request
        .exclude_directories
        .iter()
        .cloned()
        .collect::<HashSet<_>>();
    let root = canonicalize_directory(root, "discovery root")?;
    let mut builder = WalkBuilder::new(&root);
    builder
        .follow_links(false)
        .hidden(true)
        .ignore(true)
        .git_ignore(true)
        .git_exclude(true)
        .git_global(false)
        .require_git(false)
        .parents(true)
        .max_depth(Some(request.max_depth))
        .sort_by_file_path(|left, right| left.cmp(right))
        .filter_entry(move |entry| is_allowed_entry(entry, &excluded));

    let mut paths = Vec::new();
    let mut completion = check_start_checkpoint(control)?;
    if completion == WorkCompletion::Complete {
        completion = collect_named_files(&root, request, control, builder, &mut paths)?;
    }
    paths.truncate(request.limit);

    Ok(NamedFileResult { paths, completion })
}

fn collect_named_files(
    root: &Path,
    request: &NamedFileRequest,
    control: &WorkControl,
    builder: WalkBuilder,
    paths: &mut Vec<String>,
) -> Result<WorkCompletion, DiscoveryError> {
    for (index, walked) in builder.build().enumerate() {
        match control.check_stopped_periodically(index + 1, 128) {
            Ok(()) => (),
            Err(WorkStopped::Cancelled) => return Err(DiscoveryError::Cancelled),
            Err(WorkStopped::Deadline) => return Ok(WorkCompletion::DeadlineReached),
        }
        let Ok(entry) = walked else {
            continue;
        };
        if entry.depth() == 0 || !entry.file_type().is_some_and(|kind| kind.is_dir()) {
            continue;
        }

        let candidate = entry.path().join(&request.filename);
        if !fs::metadata(&candidate).is_ok_and(|metadata| metadata.is_file()) {
            continue;
        }
        paths.push(format_relative_path(root, &candidate)?);
        if paths.len() > request.limit {
            return Ok(WorkCompletion::FileLimitReached);
        }
    }

    check_finish_checkpoint(control)
}

fn check_start_checkpoint(control: &WorkControl) -> Result<WorkCompletion, DiscoveryError> {
    match control.check_stopped() {
        Ok(()) => Ok(WorkCompletion::Complete),
        Err(WorkStopped::Cancelled) => Err(DiscoveryError::Cancelled),
        Err(WorkStopped::Deadline) => Ok(WorkCompletion::DeadlineReached),
    }
}

fn check_finish_checkpoint(control: &WorkControl) -> Result<WorkCompletion, DiscoveryError> {
    check_start_checkpoint(control)
}

fn canonicalize_directory(path: &Path, label: &str) -> Result<PathBuf, DiscoveryError> {
    let canonical = path.canonicalize().map_err(|error| {
        DiscoveryError::Path(format!(
            "cannot resolve {label} {}: {error}",
            path.display()
        ))
    })?;
    if !canonical.is_dir() {
        return Err(DiscoveryError::Path(format!("{label} must be a directory")));
    }

    Ok(canonical)
}

fn validate_request(request: &NamedFileRequest) -> Result<(), DiscoveryError> {
    validate_entry_name(&request.filename)?;
    for name in &request.exclude_directories {
        validate_entry_name(name)?;
    }
    if !(1..=MAX_DEPTH).contains(&request.max_depth) {
        return Err(DiscoveryError::Configuration(format!(
            "named file discovery depth must be between one and {MAX_DEPTH}"
        )));
    }
    if !(1..=MAX_RESULTS).contains(&request.limit) {
        return Err(DiscoveryError::Configuration(format!(
            "named file discovery limit must be between one and {MAX_RESULTS}"
        )));
    }

    Ok(())
}

fn format_relative_path(root: &Path, path: &Path) -> Result<String, DiscoveryError> {
    let relative = path
        .strip_prefix(root)
        .map_err(|_| DiscoveryError::Path("file discovery returned an external path".to_owned()))?;
    Ok(relative
        .components()
        .map(|component| component.as_os_str().to_string_lossy())
        .collect::<Vec<_>>()
        .join("/"))
}

fn is_allowed_entry(entry: &DirEntry, excluded: &HashSet<String>) -> bool {
    if entry.depth() == 0 || !entry.file_type().is_some_and(|kind| kind.is_dir()) {
        return true;
    }

    !excluded.contains(entry.file_name().to_string_lossy().as_ref())
}
