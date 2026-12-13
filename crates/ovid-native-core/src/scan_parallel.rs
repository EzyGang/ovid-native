use std::{
    mem,
    num::NonZero,
    path::{Path, PathBuf},
    sync::{
        Mutex, PoisonError,
        atomic::{AtomicBool, AtomicUsize, Ordering},
    },
    thread,
};

use ignore::{DirEntry, ParallelVisitor, ParallelVisitorBuilder, WalkState};

use crate::scan::{create_walk_builder, create_walk_error, is_within_deadline};
use crate::scan_entry::ScanCandidate;
use crate::scan_found::{Found, merge};
use crate::selection::Selection;
use crate::{
    ScanOrder, ScanRequest, ScanResult, WorkCompletion, WorkControl, WorkStopped, WorkspaceError,
};

pub(crate) fn scan(
    root: &Path,
    request: &ScanRequest,
    control: &WorkControl,
) -> Result<ScanResult, WorkspaceError> {
    let (mut builder, selections) = create_walk_builder(root, request)?;
    builder.threads(
        thread::available_parallelism()
            .map_or(1, NonZero::get)
            .min(12),
    );
    // Each canonical duplicate removes at most one entry, and only an exact selection can select
    // a duplicate. This capacity thus keeps the first `max_files + 1` distinct entries.
    let capacity = request
        .max_files
        .saturating_add(1)
        .saturating_add(request.selections.len());
    let shared = Shared {
        root,
        request,
        control,
        selections: &selections,
        capacity,
        draining: AtomicBool::new(false),
        kept: AtomicUsize::new(0),
        results: Mutex::new(Vec::new()),
    };
    builder
        .build_parallel()
        .visit(&mut Visitors { shared: &shared });
    let found = shared
        .results
        .into_inner()
        .unwrap_or_else(PoisonError::into_inner);

    let mut result = merge(found, request, capacity)?;
    if result.completion == WorkCompletion::Complete
        && !is_within_deadline(control.check_stopped())?
    {
        result.completion = WorkCompletion::DeadlineReached;
    }
    Ok(result)
}

struct Shared<'s> {
    root: &'s Path,
    request: &'s ScanRequest,
    control: &'s WorkControl,
    selections: &'s [Selection],
    capacity: usize,
    draining: AtomicBool,
    kept: AtomicUsize,
    results: Mutex<Vec<Found>>,
}

struct Visitors<'s> {
    shared: &'s Shared<'s>,
}

struct Worker<'s> {
    shared: &'s Shared<'s>,
    walked: usize,
    found: Found,
}

impl<'s> ParallelVisitorBuilder<'s> for Visitors<'s> {
    fn build(&mut self) -> Box<dyn ParallelVisitor + 's> {
        Box::new(Worker {
            shared: self.shared,
            walked: 0,
            found: Found::default(),
        })
    }
}

impl ParallelVisitor for Worker<'_> {
    fn visit(&mut self, walked: Result<DirEntry, ignore::Error>) -> WalkState {
        let checked = self
            .shared
            .control
            .check_stopped_periodically(self.walked, 128);
        self.walked += 1;
        match checked {
            Ok(()) => (),
            Err(WorkStopped::Cancelled) => {
                self.found.cancelled = true;
                return WalkState::Quit;
            }
            Err(WorkStopped::Deadline) => self.shared.draining.store(true, Ordering::Relaxed),
        }
        let entry = match walked {
            Ok(entry) => entry,
            Err(error) => {
                let position = find_error_path(&error)
                    .unwrap_or(self.shared.root)
                    .to_path_buf();
                return self.fail(position, create_walk_error());
            }
        };
        if self.shared.draining.load(Ordering::Relaxed) {
            return self.drain(entry);
        }
        if self.found.is_beyond(entry.path()) {
            return WalkState::Skip;
        }
        let position = entry.path().to_path_buf();
        match self.admit(entry) {
            Ok(Some(state)) => state,
            Ok(None) => {
                self.found.skip(position);
                WalkState::Continue
            }
            Err(error) => self.fail(position, error),
        }
    }
}

impl Worker<'_> {
    fn fail(&mut self, position: PathBuf, error: WorkspaceError) -> WalkState {
        self.found.fail(position, error);
        match self.shared.request.order {
            ScanOrder::Path => WalkState::Skip,
            ScanOrder::Unordered => WalkState::Quit,
        }
    }

    fn drain(&mut self, entry: DirEntry) -> WalkState {
        self.found.deadline = true;
        match self.shared.request.order {
            ScanOrder::Path => {
                self.found.pend(entry.into_path());
                WalkState::Skip
            }
            ScanOrder::Unordered => WalkState::Quit,
        }
    }

    fn admit(&mut self, entry: DirEntry) -> Result<Option<WalkState>, WorkspaceError> {
        let Shared {
            root,
            request,
            selections,
            capacity,
            ..
        } = self.shared;
        let Some(candidate) = ScanCandidate::select(root, entry, selections, request.file_kind)?
        else {
            return Ok(None);
        };
        let identity = candidate.resolve_identity(root)?;
        let entry = candidate.into_entry(request.metadata)?;
        let link = (identity != entry.path).then_some(identity);
        self.found.keep(entry, link, *capacity);
        if request.order == ScanOrder::Unordered
            && self.shared.kept.fetch_add(1, Ordering::Relaxed) + 1 >= *capacity
        {
            return Ok(Some(WalkState::Quit));
        }

        Ok(Some(WalkState::Continue))
    }
}

impl Drop for Worker<'_> {
    fn drop(&mut self) {
        self.shared
            .results
            .lock()
            .unwrap_or_else(PoisonError::into_inner)
            .push(mem::take(&mut self.found));
    }
}

fn find_error_path(error: &ignore::Error) -> Option<&Path> {
    match error {
        ignore::Error::WithPath { path, .. } => Some(path),
        ignore::Error::Loop { child, .. } => Some(child),
        ignore::Error::WithLineNumber { err, .. } | ignore::Error::WithDepth { err, .. } => {
            find_error_path(err)
        }
        ignore::Error::Partial(_)
        | ignore::Error::Io(_)
        | ignore::Error::Glob { .. }
        | ignore::Error::UnrecognizedFileType(_)
        | ignore::Error::InvalidDefinition => None,
    }
}
