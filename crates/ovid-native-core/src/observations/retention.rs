use crate::{ObservationLedger, RenderedLine};

impl ObservationLedger {
    /// Returns `true` when [`ObservationLedger::record`] of these lines evicts no other entry.
    ///
    /// `rendered` must be sorted by line number. `retention` is the maximum number of entries and
    /// the maximum number of retained bytes.
    #[must_use]
    pub fn has_room(
        &self,
        path: &str,
        digest: &str,
        rendered: &[RenderedLine],
        retention: (usize, usize),
    ) -> bool {
        let (max_entries, max_bytes) = retention;
        let key = (path.to_owned(), digest.to_owned());
        let (entries, replaced_bytes, kept_lines) = match self.entries.get(&key) {
            Some(entry) => (
                self.entries.len(),
                entry.retained_bytes,
                entry
                    .line_digests
                    .keys()
                    .filter(|number| {
                        rendered
                            .binary_search_by_key(*number, |line| line.number)
                            .is_err()
                    })
                    .count(),
            ),
            None => (self.entries.len().saturating_add(1), 0, 0),
        };
        let bytes = self
            .retained_bytes
            .saturating_sub(replaced_bytes)
            .saturating_add(compute_retained_size(path, kept_lines + rendered.len()));
        entries <= max_entries && bytes <= max_bytes
    }

    pub(super) fn evict(
        &mut self,
        max_entries: usize,
        max_bytes: usize,
        protected: &(String, String),
    ) {
        while self.entries.len() > max_entries || self.retained_bytes > max_bytes {
            let candidate = self
                .entries
                .iter()
                .filter(|(key, _)| *key != protected)
                .min_by_key(|(_, entry)| entry.last_used)
                .map(|(key, _)| key.clone());
            let Some(key) = candidate else {
                break;
            };
            if let Some(entry) = self.entries.remove(&key) {
                self.retained_bytes = self.retained_bytes.saturating_sub(entry.retained_bytes);
            }
        }
    }
}

pub(super) fn compute_retained_size(path: &str, line_count: usize) -> usize {
    let tag_bytes = 4;
    let digest_bytes = 64;
    path.len() + tag_bytes + digest_bytes + line_count * (size_of::<usize>() + digest_bytes)
}
