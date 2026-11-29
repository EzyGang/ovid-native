pub(crate) mod python;
#[cfg(test)]
mod tests;

use std::collections::{HashMap, HashSet};
use std::sync::{Mutex, MutexGuard};

use crate::workspace::hashline_types::{HashlineRegister, HashlineSection};
use crate::workspace::{
    Cancellation, EditPolicy, EditResult, MutationContext, PolicyGeneration, Workspace,
    WorkspaceError,
};

#[derive(Clone, Debug)]
pub(crate) struct EditModeSelection {
    pub mode: String,
    pub generation: u64,
}

/// Edit state of one workspace session: the edit mode, the edit policy and the Hashline named
/// registers. Edit mode and edit policy changes do not take the cross-process workspace lock.
#[derive(Debug)]
pub(crate) struct FilesState {
    workspace: Workspace,
    named_registers: Mutex<HashMap<String, HashlineRegister>>,
    edit_mode: Mutex<EditModeSelection>,
    registered_edit_modes: Mutex<HashSet<String>>,
    edit_policy: Mutex<PolicyGeneration<EditPolicy>>,
}

impl FilesState {
    pub(crate) fn new(workspace: Workspace) -> Self {
        Self {
            workspace,
            named_registers: Mutex::new(HashMap::new()),
            edit_mode: Mutex::new(EditModeSelection {
                mode: "apply_patch".to_owned(),
                generation: 1,
            }),
            registered_edit_modes: Mutex::new(
                ["hashline", "replace", "patch", "apply_patch"]
                    .into_iter()
                    .map(str::to_owned)
                    .collect(),
            ),
            edit_policy: Mutex::new(PolicyGeneration {
                policy: EditPolicy::default(),
                generation: 1,
            }),
        }
    }

    pub(crate) fn workspace(&self) -> &Workspace {
        &self.workspace
    }

    pub(crate) fn close(&self) {
        if let Ok(mut registers) = self.named_registers.lock() {
            registers.clear();
        }
    }

    pub(crate) fn edit_mode(&self) -> Result<EditModeSelection, WorkspaceError> {
        self.workspace.ensure_open()?;
        Ok(lock(&self.edit_mode)?.clone())
    }

    pub(crate) fn set_edit_mode(&self, mode: &str) -> Result<EditModeSelection, WorkspaceError> {
        self.workspace.ensure_open()?;
        let mut current = lock(&self.edit_mode)?;
        if !lock(&self.registered_edit_modes)?.contains(mode) {
            return Err(WorkspaceError::EditMode(format!(
                "workspace edit mode is not registered: {mode}"
            )));
        }
        if current.mode != mode {
            current.mode = mode.to_owned();
            current.generation = current.generation.saturating_add(1);
        }
        Ok(current.clone())
    }

    pub(crate) fn register_edit_mode(&self, mode: &str) -> Result<(), WorkspaceError> {
        self.workspace.ensure_open()?;
        if !mode.contains('.') || mode.starts_with('.') || mode.ends_with('.') {
            return Err(WorkspaceError::EditMode(format!(
                "custom workspace edit mode must be namespaced: {mode}"
            )));
        }
        lock(&self.registered_edit_modes)?.insert(mode.to_owned());
        Ok(())
    }

    pub(crate) fn edit_policy(&self) -> Result<PolicyGeneration<EditPolicy>, WorkspaceError> {
        self.workspace.ensure_open()?;
        Ok(lock(&self.edit_policy)?.clone())
    }

    pub(crate) fn set_edit_policy(
        &self,
        policy: EditPolicy,
    ) -> Result<PolicyGeneration<EditPolicy>, WorkspaceError> {
        self.workspace.ensure_open()?;
        let mut current = lock(&self.edit_policy)?;
        current.replace(policy);
        Ok(current.clone())
    }

    /// Captures the edit mode and both policy generations for one later mutation.
    pub(crate) fn capture_mutation(
        &self,
        mode: Option<String>,
    ) -> Result<MutationContext, WorkspaceError> {
        let selection = self.edit_mode()?;
        let mode = mode.unwrap_or(selection.mode);
        if !lock(&self.registered_edit_modes)?.contains(&mode) {
            return Err(WorkspaceError::EditMode(format!(
                "workspace edit mode is not registered: {mode}"
            )));
        }
        let policy = self.workspace.policy()?;
        let edit_policy = self.edit_policy()?;

        Ok(MutationContext {
            mode,
            mode_generation: selection.generation,
            policy_generation: policy.generation,
            policy: policy.policy,
            edit_policy_generation: edit_policy.generation,
            edit_policy: edit_policy.policy,
            cancellation: Cancellation::new(),
        })
    }

    pub(crate) fn apply_hashline(
        &self,
        sections: &[HashlineSection],
        context: &MutationContext,
    ) -> Result<EditResult, WorkspaceError> {
        let mut registers = lock(&self.named_registers)?;
        self.workspace
            .apply_hashline(sections, context, &mut registers)
    }
}

fn lock<T>(mutex: &Mutex<T>) -> Result<MutexGuard<'_, T>, WorkspaceError> {
    mutex
        .lock()
        .map_err(|_| WorkspaceError::Configuration("files state lock is unavailable".to_owned()))
}
