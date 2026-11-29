use crate::workspace::{MutationContext, Workspace, WorkspaceError};

#[derive(Clone, Debug, PartialEq)]
pub(crate) struct WorkspacePolicy {
    pub max_read_bytes: u64,
    pub max_observation_file_bytes: u64,
    pub max_observation_entries: usize,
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

#[derive(Clone, Debug, PartialEq)]
pub(crate) struct EditPolicy {
    pub allow_fuzzy_replace: bool,
    pub fuzzy_replace_threshold: f64,
    pub create_parent_directories: bool,
}

impl Default for EditPolicy {
    fn default() -> Self {
        Self {
            allow_fuzzy_replace: false,
            fuzzy_replace_threshold: 0.9,
            create_parent_directories: false,
        }
    }
}

#[derive(Clone, Debug)]
pub(crate) struct PolicyGeneration<P> {
    pub policy: P,
    pub generation: u64,
}

impl<P> PolicyGeneration<P>
where
    P: PartialEq,
{
    pub(crate) fn replace(&mut self, policy: P) {
        if self.policy != policy {
            self.policy = policy;
            self.generation = self.generation.saturating_add(1);
        }
    }
}

impl Workspace {
    pub(crate) fn policy(&self) -> Result<PolicyGeneration<WorkspacePolicy>, WorkspaceError> {
        self.ensure_open()?;
        Ok(self.lock(&self.state.policy)?.clone())
    }

    pub(crate) fn set_policy(
        &self,
        policy: WorkspacePolicy,
    ) -> Result<PolicyGeneration<WorkspacePolicy>, WorkspaceError> {
        let _coordinator = self.write_guard()?;

        self.ensure_open()?;
        let mut current = self.lock(&self.state.policy)?;
        current.replace(policy);
        Ok(current.clone())
    }

    pub(crate) fn validate_mutation(
        &self,
        context: &MutationContext,
        expected_mode: &str,
    ) -> Result<(), WorkspaceError> {
        if context.mode != expected_mode {
            return Err(WorkspaceError::EditMode(format!(
                "captured edit mode does not match mutation: {} != {expected_mode}",
                context.mode
            )));
        }

        context.ensure_active()
    }
}
