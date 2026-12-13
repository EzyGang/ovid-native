use std::{
    cmp::Ordering,
    collections::HashSet,
    path::{self, Path, PathBuf},
};

use crate::{ScanOrder, ScanRequest, ScanResult, WorkCompletion, WorkspaceEntry, WorkspaceError};

/// The entries that one walker thread finds.
///
/// After `kept` holds `2 * capacity` entries, it keeps only the first `capacity` entries in path
/// order. `cutoff` is then the last kept entry, and `skipped` keeps only the positions before it.
/// `pending` is the first entry that the walk does not visit after the deadline.
#[derive(Default)]
pub(crate) struct Found {
    kept: Vec<Kept>,
    cutoff: Option<PathBuf>,
    skipped: Vec<PathBuf>,
    pending: Option<PathBuf>,
    error: Option<(PathBuf, WorkspaceError)>,
    pub(crate) cancelled: bool,
    pub(crate) deadline: bool,
}

pub(crate) fn merge(
    found: Vec<Found>,
    request: &ScanRequest,
    capacity: usize,
) -> Result<ScanResult, WorkspaceError> {
    let mut merged = Found::default();
    for value in found {
        merged.absorb(value);
    }
    if merged.cancelled {
        return Err(WorkspaceError::Cancelled);
    }
    let mut skipped = merged.skipped;
    let mut entries = collect_distinct(
        merged.kept,
        capacity,
        request.max_files,
        merged.pending.as_deref(),
        &mut skipped,
    );

    let (completion, boundary) = match entries.get(request.max_files) {
        Some(cutoff) => (WorkCompletion::FileLimitReached, Some(cutoff.path.clone())),
        None if merged.deadline => (WorkCompletion::DeadlineReached, merged.pending),
        None => (WorkCompletion::Complete, None),
    };
    let before = |position: &Path| boundary.as_deref().is_none_or(|bound| position < bound);
    if let Some((position, error)) = merged.error
        && before(&position)
    {
        return Err(error);
    }
    let skipped_entries = skipped.iter().filter(|position| before(position)).count();
    let scanned_entries = entries.len().min(request.max_files.saturating_add(1));
    entries.truncate(request.max_files);
    if request.order == ScanOrder::Path {
        entries.sort_by(|left, right| left.relative.cmp(&right.relative));
    }
    Ok(ScanResult {
        entries,
        scanned_entries,
        skipped_entries,
        completion,
    })
}

/// One kept entry and, for a file symbolic link, the canonical path of its target.
struct Kept {
    entry: WorkspaceEntry,
    link: Option<PathBuf>,
}

impl Found {
    pub(crate) fn is_beyond(&self, path: &Path) -> bool {
        self.cutoff
            .as_deref()
            .is_some_and(|cutoff| compare_path_order(path, cutoff) == Ordering::Greater)
    }

    pub(crate) fn keep(&mut self, entry: WorkspaceEntry, link: Option<PathBuf>, capacity: usize) {
        self.kept.push(Kept { entry, link });
        if self.kept.len() < capacity.saturating_mul(2) {
            return;
        }
        let (_, last, _) = self.kept.select_nth_unstable(capacity - 1);
        let cutoff = last.entry.path.clone();
        self.kept.truncate(capacity);
        self.skipped
            .retain(|position| compare_path_order(position, &cutoff) == Ordering::Less);
        self.cutoff = Some(cutoff);
    }

    pub(crate) fn skip(&mut self, position: PathBuf) {
        self.skipped.push(position);
    }

    pub(crate) fn pend(&mut self, position: PathBuf) {
        if self.pending.as_ref().is_none_or(|first| position < *first) {
            self.pending = Some(position);
        }
    }

    pub(crate) fn fail(&mut self, position: PathBuf, error: WorkspaceError) {
        if self
            .error
            .as_ref()
            .is_none_or(|(first, _)| position < *first)
        {
            self.error = Some((position, error));
        }
    }

    fn absorb(&mut self, mut other: Self) {
        self.kept.append(&mut other.kept);
        self.skipped.append(&mut other.skipped);
        if let Some(position) = other.pending {
            self.pend(position);
        }
        if let Some((position, error)) = other.error {
            self.fail(position, error);
        }
        self.cancelled |= other.cancelled;
        self.deadline |= other.deadline;
    }
}

/// Returns the distinct entries before `pending`, in path order when the order changes the result.
fn collect_distinct(
    mut kept: Vec<Kept>,
    capacity: usize,
    max_files: usize,
    pending: Option<&Path>,
    skipped: &mut Vec<PathBuf>,
) -> Vec<WorkspaceEntry> {
    if let Some(pending) = pending {
        kept.retain(|value| compare_path_order(&value.entry.path, pending) == Ordering::Less);
    }
    if kept.len() > capacity {
        kept.select_nth_unstable(capacity);
        kept.truncate(capacity);
    }
    let links = kept
        .iter()
        .filter_map(|value| value.link.clone())
        .collect::<HashSet<_>>();
    if kept.len() > max_files || !links.is_empty() {
        kept.sort_unstable();
    }
    let mut identities = HashSet::new();

    kept.into_iter()
        .filter_map(|Kept { entry, link }| {
            let identity = link.as_deref().unwrap_or(&entry.path);
            if links.is_empty()
                || !links.contains(identity)
                || identities.insert(identity.to_path_buf())
            {
                return Some(entry);
            }
            skipped.push(entry.path);
            None
        })
        .collect()
}

/// Compares two paths component by component, as [`Path::cmp`] does for the walked paths.
///
/// A separator compares lower than each byte of a name. The first byte that differs thus gives
/// the component order without a parse of the components.
fn compare_path_order(left: &Path, right: &Path) -> Ordering {
    let (left, right) = (
        left.as_os_str().as_encoded_bytes(),
        right.as_os_str().as_encoded_bytes(),
    );
    let common = left.iter().zip(right).take_while(|(l, r)| l == r).count();
    let key =
        |byte: &u8| (!byte.is_ascii() || !path::is_separator(char::from(*byte))).then_some(*byte);

    left.get(common).map(key).cmp(&right.get(common).map(key))
}

impl PartialEq for Kept {
    fn eq(&self, other: &Self) -> bool {
        self.cmp(other) == Ordering::Equal
    }
}

impl Eq for Kept {}

impl PartialOrd for Kept {
    fn partial_cmp(&self, other: &Self) -> Option<Ordering> {
        Some(self.cmp(other))
    }
}

impl Ord for Kept {
    fn cmp(&self, other: &Self) -> Ordering {
        compare_path_order(&self.entry.path, &other.entry.path)
    }
}
