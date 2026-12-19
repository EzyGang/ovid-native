mod retention;

use std::collections::{HashMap, HashSet};

use crate::observation_types::{
    Authorization, EditSpan, ObservationReceipt, RenderedLine, build_line_ranges,
};
use crate::{NormalizedText, WorkspaceError, compute_sha256};

use self::retention::compute_retained_size;

/// The bounded record of the file contents and lines that readers saw.
///
/// The ledger keys each entry by path and content digest. The four-character tag of a digest
/// identifies the entry for a later edit. When two contents of one path share a tag, that tag
/// stays ambiguous for the life of the ledger. The ledger evicts the least recently used entries
/// to stay within its retention limits.
#[derive(Debug, Default)]
pub struct ObservationLedger {
    entries: HashMap<(String, String), ObservationEntry>,
    tags: HashMap<(String, String), TagState>,
    collision_tombstones: HashSet<(String, String)>,
    retained_bytes: usize,
    clock: u64,
}

#[derive(Debug)]
struct ObservationEntry {
    receipt: ObservationReceipt,
    line_digests: HashMap<usize, String>,
    retained_bytes: usize,
    last_used: u64,
}

#[derive(Clone, Debug)]
enum TagState {
    Digest(String),
    Collision,
}

impl ObservationLedger {
    /// Records that a reader saw the `rendered` lines of `text` at `path`, and returns the receipt.
    ///
    /// The lines merge into an existing entry for the same content. `retention` is the maximum
    /// number of entries and the maximum number of retained bytes. Returns
    /// [`WorkspaceError::ObservationNotFound`] when the new entry alone exceeds the limits.
    pub fn record(
        &mut self,
        path: &str,
        text: &NormalizedText,
        generation: u64,
        rendered: &[RenderedLine],
        complete_presentation: bool,
        retention: (usize, usize),
    ) -> Result<ObservationReceipt, WorkspaceError> {
        let line_digests = digest_rendered(text, rendered);
        self.insert_lines(
            path,
            text,
            generation,
            line_digests,
            complete_presentation,
            retention,
        )
    }

    /// Records the `rendered` lines of the edited `text` and carries the observed lines over.
    ///
    /// `carried` is the authorization of the edit and the span that the edit changed. Each line
    /// of the authorization outside the span moves to its line in `text` when the line content is
    /// unchanged. The entry is complete when it holds every line of `text`. Returns the same
    /// errors as [`ObservationLedger::record`].
    pub fn record_carried(
        &mut self,
        path: &str,
        text: &NormalizedText,
        generation: u64,
        rendered: &[RenderedLine],
        carried: (&Authorization, EditSpan),
        retention: (usize, usize),
    ) -> Result<ObservationReceipt, WorkspaceError> {
        let (authorization, span) = carried;
        let mut line_digests = authorization.carry_lines(text, span);
        line_digests.extend(digest_rendered(text, rendered));
        let complete_presentation = line_digests.len() == text.count_lines();
        self.insert_lines(
            path,
            text,
            generation,
            line_digests,
            complete_presentation,
            retention,
        )
    }

    fn insert_lines(
        &mut self,
        path: &str,
        text: &NormalizedText,
        generation: u64,
        line_digests: HashMap<usize, String>,
        complete_presentation: bool,
        retention: (usize, usize),
    ) -> Result<ObservationReceipt, WorkspaceError> {
        let (max_entries, max_bytes) = retention;
        let digest = compute_sha256(text.source.as_bytes());
        let tag = digest[..4].to_ascii_uppercase();
        let tag_key = (path.to_owned(), tag.clone());
        self.register_tag(&tag_key, &digest);

        self.clock = self.clock.saturating_add(1);
        let key = (path.to_owned(), digest.clone());
        if let Some(entry) = self.entries.get_mut(&key) {
            self.retained_bytes = self.retained_bytes.saturating_sub(entry.retained_bytes);
            entry.line_digests.extend(line_digests);
            entry.receipt.visible_ranges = build_line_ranges(entry.line_digests.keys().copied());
            entry.receipt.complete_presentation |= complete_presentation;
            entry.receipt.generation = generation;
            entry.last_used = self.clock;
            entry.retained_bytes = compute_retained_size(path, entry.line_digests.len());
            self.retained_bytes = self.retained_bytes.saturating_add(entry.retained_bytes);
        } else {
            let receipt = ObservationReceipt {
                path: path.to_owned(),
                tag,
                content_sha256: digest,
                generation,
                visible_ranges: build_line_ranges(line_digests.keys().copied()),
                complete_presentation,
            };
            let mut entry = ObservationEntry {
                receipt,
                line_digests,
                retained_bytes: 0,
                last_used: self.clock,
            };
            entry.retained_bytes = compute_retained_size(path, entry.line_digests.len());
            self.retained_bytes = self.retained_bytes.saturating_add(entry.retained_bytes);
            self.entries.insert(key.clone(), entry);
        }

        self.evict(max_entries, max_bytes, &key);
        self.entries
            .get(&key)
            .map(|entry| entry.receipt.clone())
            .ok_or_else(|| {
                WorkspaceError::ObservationNotFound(
                    "workspace observation exceeded retention limits".to_owned(),
                )
            })
    }

    /// Authorizes the content with digest `current_digest` through the observation `tag`.
    ///
    /// Returns [`WorkspaceError::ObservationCollision`] for an ambiguous tag,
    /// [`WorkspaceError::Stale`] when the tag names other content, and
    /// [`WorkspaceError::ObservationNotFound`] when the ledger does not hold the tag.
    pub fn resolve(
        &mut self,
        path: &str,
        tag: &str,
        current_digest: &str,
    ) -> Result<Authorization, WorkspaceError> {
        let normalized_tag = tag.to_ascii_uppercase();
        let tag_key = (path.to_owned(), normalized_tag.clone());
        match self.tags.get(&tag_key) {
            Some(TagState::Collision) => {
                return Err(WorkspaceError::ObservationCollision(format!(
                    "workspace observation tag is ambiguous: {path}#{normalized_tag}"
                )));
            }
            Some(TagState::Digest(digest)) if digest == current_digest => (),
            Some(TagState::Digest(_)) => {
                return Err(WorkspaceError::Stale(format!(
                    "workspace observation is stale: {path}#{normalized_tag}"
                )));
            }
            None => {
                return Err(WorkspaceError::ObservationNotFound(format!(
                    "workspace observation was not retained: {path}#{normalized_tag}"
                )));
            }
        }

        self.authorize(path, current_digest)
    }

    /// Authorizes the content that the observation `tag` names, without a check of the file.
    ///
    /// Returns [`WorkspaceError::ObservationCollision`] for an ambiguous tag and
    /// [`WorkspaceError::ObservationNotFound`] for a tag that the ledger does not hold.
    pub fn resolve_tag(&mut self, path: &str, tag: &str) -> Result<Authorization, WorkspaceError> {
        let normalized_tag = tag.to_ascii_uppercase();
        let tag_key = (path.to_owned(), normalized_tag.clone());
        let digest = match self.tags.get(&tag_key) {
            Some(TagState::Collision) => {
                return Err(WorkspaceError::ObservationCollision(format!(
                    "workspace observation tag is ambiguous: {path}#{normalized_tag}"
                )));
            }
            Some(TagState::Digest(digest)) => digest.clone(),
            None => {
                return Err(WorkspaceError::ObservationNotFound(format!(
                    "workspace observation was not retained: {path}#{normalized_tag}"
                )));
            }
        };
        let key = (path.to_owned(), digest);
        self.use_entry(&key).ok_or_else(|| {
            WorkspaceError::ObservationNotFound(format!(
                "workspace observation was evicted: {path}#{normalized_tag}"
            ))
        })
    }

    /// Authorizes the current content of `path` with digest `current_digest`.
    ///
    /// Returns [`WorkspaceError::ObservedLineChanged`] when the ledger holds only other contents
    /// of the path, and [`WorkspaceError::ObservationNotFound`] when it holds none.
    pub fn authorize_current(
        &mut self,
        path: &str,
        current_digest: &str,
    ) -> Result<Authorization, WorkspaceError> {
        self.authorize(path, current_digest)
    }

    fn authorize(&mut self, path: &str, digest: &str) -> Result<Authorization, WorkspaceError> {
        let tag = digest[..4].to_ascii_uppercase();
        let tag_key = (path.to_owned(), tag.clone());
        if self.collision_tombstones.contains(&tag_key) {
            return Err(WorkspaceError::ObservationCollision(format!(
                "workspace observation tag is ambiguous: {path}#{tag}"
            )));
        }

        let key = (path.to_owned(), digest.to_owned());
        match self.use_entry(&key) {
            Some(authorization) => Ok(authorization),
            None if self
                .entries
                .keys()
                .any(|(entry_path, _)| entry_path == path) =>
            {
                Err(WorkspaceError::ObservedLineChanged(format!(
                    "workspace file changed after it was observed: {path}"
                )))
            }
            None => Err(WorkspaceError::ObservationNotFound(format!(
                "workspace file must be read before mutation: {path}"
            ))),
        }
    }

    fn use_entry(&mut self, key: &(String, String)) -> Option<Authorization> {
        let entry = self.entries.get_mut(key)?;
        self.clock = self.clock.saturating_add(1);
        entry.last_used = self.clock;
        Some(Authorization::new(
            entry.receipt.clone(),
            entry.line_digests.clone(),
        ))
    }

    fn register_tag(&mut self, key: &(String, String), digest: &str) {
        match self.tags.get(key) {
            Some(TagState::Digest(existing)) if existing != digest => {
                self.tags.insert(key.clone(), TagState::Collision);
                self.collision_tombstones.insert(key.clone());
            }
            Some(_) => (),
            None => {
                self.tags
                    .insert(key.clone(), TagState::Digest(digest.to_owned()));
            }
        }
    }
}

fn digest_rendered(text: &NormalizedText, rendered: &[RenderedLine]) -> HashMap<usize, String> {
    rendered
        .iter()
        .filter_map(|line| {
            let source = text.get_line(line.number)?;
            Some((line.number, compute_sha256(source.as_bytes())))
        })
        .collect()
}
