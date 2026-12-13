use std::{
    collections::HashSet,
    ops::ControlFlow,
    path::{Path, PathBuf},
    sync::Arc,
};

use ignore::{DirEntry, WalkBuilder};

use crate::path::format_relative_path;
use crate::scan_entry::ScanCandidate;
use crate::scan_parallel;
use crate::selection::{
    Selection, build_excluded_directories, build_selections, is_relevant_directory, is_selected,
};
use crate::{
    ScanOrder, ScanRequest, ScanResult, ScanSummary, WorkCompletion, WorkControl, WorkStopped,
    Workspace, WorkspaceEntry, WorkspaceError,
};

impl Workspace {
    /// Lists the workspace entries that `request` selects.
    ///
    /// The scan walks the workspace on a pool of at most 12 threads. The scan does not follow
    /// directory symbolic links. It returns a symbolic link to a file only when a selection names
    /// that link exactly.
    ///
    /// With [`ScanOrder::Path`], the result is deterministic:
    ///
    /// - The scan keeps the first `max_files` entries in path order. Path order compares the
    ///   relative paths component by component.
    /// - When two entries resolve to the same file, the scan keeps the entry that comes first in
    ///   path order.
    /// - The scan sorts the entries by the relative path string.
    /// - Without a deadline, the entries, the counts, the completion and the errors are equal to
    ///   those of [`Workspace::scan_each`] after the same sort.
    ///
    /// To find the first entries, a [`ScanOrder::Path`] scan can walk past the entry limit. With
    /// [`ScanOrder::Unordered`], the scan stops when it finds more than `max_files` entries. The
    /// entries and the counts can then change from one scan to the next.
    ///
    /// A deadline ends the scan with [`WorkCompletion::DeadlineReached`]. With
    /// [`ScanOrder::Path`], the entries are then the first entries of the complete result in path
    /// order. A cancellation returns [`WorkspaceError::Cancelled`].
    pub fn scan(
        &self,
        request: &ScanRequest,
        control: &WorkControl,
    ) -> Result<ScanResult, WorkspaceError> {
        self.ensure_open()?;
        scan_parallel::scan(self.root(), request, control)
    }

    /// Walks the workspace entries that `request` selects on the calling thread and sends each
    /// entry to `visit`.
    ///
    /// With [`ScanOrder::Path`], the walk sends the entries in path order. Path order compares the
    /// relative paths component by component, so it can differ from the order of
    /// [`Workspace::scan`]. With [`ScanOrder::Unordered`], the walk sends the entries in the order
    /// of the directory walk. When two entries resolve to the same file, the walk sends only the
    /// first entry. The walk stops after `max_files` entries with
    /// [`WorkCompletion::FileLimitReached`].
    ///
    /// When `visit` returns [`ControlFlow::Break`], the walk stops at once and returns
    /// [`ControlFlow::Break`]. A deadline ends the walk with
    /// [`WorkCompletion::DeadlineReached`]. A cancellation returns [`WorkspaceError::Cancelled`].
    pub fn scan_each<F>(
        &self,
        request: &ScanRequest,
        control: &WorkControl,
        visit: F,
    ) -> Result<ControlFlow<(), ScanSummary>, WorkspaceError>
    where
        F: FnMut(WorkspaceEntry) -> ControlFlow<()>,
    {
        self.ensure_open()?;
        walk_in_order(self.root(), request, control, visit)
    }
}

pub(crate) fn create_walk_builder(
    root: &Path,
    request: &ScanRequest,
) -> Result<(WalkBuilder, Arc<Vec<Selection>>), WorkspaceError> {
    let selections = Arc::new(build_selections(root, &request.selections)?);
    let excluded = build_excluded_directories(&request.exclude_directories, &request.selections)?;
    let mut builder = WalkBuilder::new(root);
    builder
        .follow_links(false)
        .hidden(!request.include_hidden)
        .ignore(request.respect_gitignore)
        .git_ignore(request.respect_gitignore)
        .git_exclude(request.respect_gitignore)
        .git_global(false)
        .require_git(false)
        .parents(false);
    let filter_root = root.to_path_buf();
    let filter_selections = Arc::clone(&selections);
    builder.filter_entry(move |entry| {
        is_allowed_entry(entry, &excluded)
            && is_relevant_entry(&filter_root, entry, &filter_selections)
    });

    Ok((builder, selections))
}

pub(crate) fn is_within_deadline(result: Result<(), WorkStopped>) -> Result<bool, WorkspaceError> {
    match result {
        Ok(()) => Ok(true),
        Err(WorkStopped::Deadline) => Ok(false),
        Err(WorkStopped::Cancelled) => Err(WorkspaceError::Cancelled),
    }
}

pub(crate) fn create_walk_error() -> WorkspaceError {
    WorkspaceError::Path("workspace scan failed".to_owned())
}

struct OrderedWalk<'a> {
    root: &'a Path,
    request: &'a ScanRequest,
    selections: &'a [Selection],
    canonical_paths: HashSet<PathBuf>,
    summary: ScanSummary,
}

fn walk_in_order<F>(
    root: &Path,
    request: &ScanRequest,
    control: &WorkControl,
    mut visit: F,
) -> Result<ControlFlow<(), ScanSummary>, WorkspaceError>
where
    F: FnMut(WorkspaceEntry) -> ControlFlow<()>,
{
    let (mut builder, selections) = create_walk_builder(root, request)?;
    if request.order == ScanOrder::Path {
        builder.sort_by_file_path(|left, right| left.cmp(right));
    }
    let mut walk = OrderedWalk {
        root,
        request,
        selections: &selections,
        canonical_paths: HashSet::new(),
        summary: ScanSummary {
            scanned_entries: 0,
            skipped_entries: 0,
            completion: WorkCompletion::Complete,
        },
    };
    for (index, walked) in builder.build().enumerate() {
        if !is_within_deadline(control.check_stopped_periodically(index, 128))? {
            walk.summary.completion = WorkCompletion::DeadlineReached;
            break;
        }
        let admitted = walk.admit(walked)?;
        if walk.summary.completion == WorkCompletion::FileLimitReached {
            break;
        }
        let Some(entry) = admitted else {
            continue;
        };
        if visit(entry).is_break() {
            return Ok(ControlFlow::Break(()));
        }
    }
    if walk.summary.completion == WorkCompletion::Complete
        && !is_within_deadline(control.check_stopped())?
    {
        walk.summary.completion = WorkCompletion::DeadlineReached;
    }

    Ok(ControlFlow::Continue(walk.summary))
}

impl OrderedWalk<'_> {
    fn admit(
        &mut self,
        walked: Result<DirEntry, ignore::Error>,
    ) -> Result<Option<WorkspaceEntry>, WorkspaceError> {
        let entry = walked.map_err(|_| create_walk_error())?;
        let selected =
            ScanCandidate::select(self.root, entry, self.selections, self.request.file_kind)?;
        let Some(candidate) = selected else {
            self.summary.skipped_entries += 1;
            return Ok(None);
        };
        if !self
            .canonical_paths
            .insert(candidate.resolve_identity(self.root)?)
        {
            self.summary.skipped_entries += 1;
            return Ok(None);
        }
        self.summary.scanned_entries += 1;
        if self.summary.scanned_entries > self.request.max_files {
            self.summary.completion = WorkCompletion::FileLimitReached;
            return Ok(None);
        }

        candidate.into_entry(self.request.metadata).map(Some)
    }
}

fn is_allowed_entry(entry: &DirEntry, excluded: &HashSet<String>) -> bool {
    let name = entry.file_name().to_string_lossy();
    name != ".git" && !excluded.contains(name.as_ref())
}

fn is_relevant_entry(root: &Path, entry: &DirEntry, selections: &[Selection]) -> bool {
    let Ok(relative) = format_relative_path(root, entry.path()) else {
        return false;
    };
    let Some(file_type) = entry.file_type() else {
        return false;
    };

    if file_type.is_dir() {
        is_relevant_directory(&relative, selections)
    } else {
        is_selected(&relative, selections)
    }
}
