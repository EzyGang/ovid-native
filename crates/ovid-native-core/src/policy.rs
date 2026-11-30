/// The read and observation limits of one workspace.
#[derive(Clone, Debug, PartialEq)]
pub struct WorkspacePolicy {
    /// The maximum number of line bytes that one read presents.
    pub max_read_bytes: u64,
    /// The maximum size of a file that the observation ledger records.
    pub max_observation_file_bytes: u64,
    /// The maximum number of entries in the observation ledger.
    pub max_observation_entries: usize,
    /// The maximum number of bytes that the observation ledger retains.
    pub max_observation_store_bytes: usize,
}

impl Default for WorkspacePolicy {
    fn default() -> Self {
        Self {
            max_read_bytes: 4 * 1024 * 1024,
            max_observation_file_bytes: 64 * 1024 * 1024,
            max_observation_entries: 4096,
            max_observation_store_bytes: 8 * 1024 * 1024,
        }
    }
}

/// A policy and the generation that identifies its value.
///
/// The generation starts at 1 and increases each time the policy value changes.
#[derive(Clone, Debug)]
pub struct PolicyGeneration<P> {
    /// The policy value.
    pub policy: P,
    /// The generation of the policy value.
    pub generation: u64,
}

impl<P> PolicyGeneration<P>
where
    P: PartialEq,
{
    /// Replaces the policy and increases the generation only when the value changes.
    pub fn replace(&mut self, policy: P) {
        if self.policy != policy {
            self.policy = policy;
            self.generation = self.generation.saturating_add(1);
        }
    }
}
