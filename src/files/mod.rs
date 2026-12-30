mod file_mutations;
pub(crate) mod hashline;
mod line_endings;
pub(crate) mod patch;
pub(crate) mod python;
mod replace;
#[cfg(test)]
mod tests;
mod text_similarity;

use std::collections::{HashMap, HashSet};
use std::sync::{Mutex, MutexGuard};

use ovid_native_core::{Cancellation, PolicyGeneration, Workspace, WorkspacePolicy};
use pyo3::prelude::*;

use crate::files::hashline::apply_hashline;
use crate::files::hashline::types::{HashlineRegister, HashlineSection};
use crate::python_boundary::native_tuples;
use crate::workspace::{EditResult, WorkspaceError};

#[derive(Clone, Debug, PartialEq)]
pub(crate) struct EditPolicy {
    pub allow_fuzzy_replace: bool,
    pub fuzzy_replace_threshold: f64,
    pub create_parent_directories: bool,
}

/// The edit mode and both policies of one mutation. Python captures it before a slow approval, so
/// a later change of the mode or a policy does not change the approved mutation.
#[pyclass(frozen, name = "NativeWorkspaceMutation")]
#[derive(Clone, Debug)]
pub(crate) struct MutationContext {
    #[pyo3(get)]
    pub mode: String,
    #[pyo3(get)]
    pub mode_generation: u64,
    #[pyo3(get)]
    pub policy_generation: u64,
    pub policy: WorkspacePolicy,
    #[pyo3(get)]
    pub edit_policy_generation: u64,
    pub edit_policy: EditPolicy,
    pub cancellation: Cancellation,
}

#[derive(Clone, Debug)]
pub(crate) struct EditModeSelection {
    pub mode: String,
    pub generation: u64,
}

native_tuples! {
    EditModeSelection { mode, generation }
}

/// Edit state of one workspace session: the edit mode, the edit policy and the Hashline named
/// registers. Edit mode and edit policy changes do not take the cross-process workspace lock.
#[pyclass(frozen, name = "NativeFilesState")]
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

    pub(crate) fn get_edit_mode(&self) -> Result<EditModeSelection, WorkspaceError> {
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

    pub(crate) fn get_edit_policy(&self) -> Result<PolicyGeneration<EditPolicy>, WorkspaceError> {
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
        let selection = self.get_edit_mode()?;
        let mode = mode.unwrap_or(selection.mode);
        if !lock(&self.registered_edit_modes)?.contains(&mode) {
            return Err(WorkspaceError::EditMode(format!(
                "workspace edit mode is not registered: {mode}"
            )));
        }
        let policy = self.workspace.get_policy()?;
        let edit_policy = self.get_edit_policy()?;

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
        apply_hashline(&self.workspace, sections, context, &mut registers)
    }
}

impl Default for EditPolicy {
    fn default() -> Self {
        Self {
            allow_fuzzy_replace: false,
            fuzzy_replace_threshold: 0.9,
            create_parent_directories: true,
        }
    }
}

impl MutationContext {
    pub(crate) fn write(
        policy: PolicyGeneration<WorkspacePolicy>,
        edit_policy: PolicyGeneration<EditPolicy>,
        cancellation: Cancellation,
    ) -> Self {
        Self {
            mode: "write".to_owned(),
            mode_generation: 1,
            policy_generation: policy.generation,
            policy: policy.policy,
            edit_policy_generation: edit_policy.generation,
            edit_policy: edit_policy.policy,
            cancellation,
        }
    }

    pub(crate) fn ensure_active(&self) -> Result<(), WorkspaceError> {
        if self.cancellation.is_cancelled() {
            return Err(WorkspaceError::Cancelled);
        }

        Ok(())
    }

    /// Checks that the captured edit mode is `expected_mode` and that the mutation is active.
    pub(crate) fn validate_mode(&self, expected_mode: &str) -> Result<(), WorkspaceError> {
        if self.mode != expected_mode {
            return Err(WorkspaceError::EditMode(format!(
                "captured edit mode does not match mutation: {} != {expected_mode}",
                self.mode
            )));
        }

        self.ensure_active()
    }
}

fn lock<T>(mutex: &Mutex<T>) -> Result<MutexGuard<'_, T>, WorkspaceError> {
    mutex
        .lock()
        .map_err(|_| WorkspaceError::Configuration("files state lock is unavailable".to_owned()))
}
