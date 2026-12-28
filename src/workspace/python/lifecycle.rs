use std::path::PathBuf;

use ovid_native_core::{PolicyGeneration, Workspace, WorkspacePolicy};
use pyo3::prelude::*;

use crate::python_boundary::register_exports;
use crate::workspace::python::NativeWorkspace;
use crate::workspace::python::errors::to_python_error;
use crate::workspace::recover;

type NativePolicy = (u64, u64, usize, usize, u64);
type NativeRecoveryReport = (String, Vec<String>, Vec<String>);

#[pyfunction]
#[pyo3(signature = (root, state_dir=None))]
fn create_workspace(root: String, state_dir: Option<PathBuf>) -> PyResult<NativeWorkspace> {
    Workspace::new(&root, state_dir)
        .map(NativeWorkspace::new)
        .map_err(|error| to_python_error(error.into()))
}

#[pyfunction]
fn recover_workspace(
    py: Python<'_>,
    workspace: PyRef<'_, NativeWorkspace>,
) -> PyResult<Vec<NativeRecoveryReport>> {
    let inner = workspace.inner.clone();
    py.detach(move || recover(&inner))
        .map(|reports| {
            reports
                .into_iter()
                .map(|report| (report.mutation_id, report.restored, report.conflicts))
                .collect()
        })
        .map_err(to_python_error)
}

#[pyfunction]
fn close_workspace(workspace: PyRef<'_, NativeWorkspace>) {
    workspace.inner.close();
}

#[pyfunction]
fn is_workspace_closed(workspace: PyRef<'_, NativeWorkspace>) -> bool {
    workspace.inner.is_closed()
}

#[pyfunction]
fn get_workspace_revision(workspace: PyRef<'_, NativeWorkspace>) -> u64 {
    workspace.inner.revision()
}

/// Records a change that another workspace on the same files reported, and returns the new revision.
#[pyfunction]
fn mark_workspace_changed(workspace: PyRef<'_, NativeWorkspace>) -> u64 {
    workspace.inner.mark_changed()
}

#[pyfunction]
fn get_workspace_policy(workspace: PyRef<'_, NativeWorkspace>) -> PyResult<NativePolicy> {
    workspace
        .inner
        .get_policy()
        .map(convert_policy_to_native)
        .map_err(|error| to_python_error(error.into()))
}

#[pyfunction]
fn set_workspace_policy(
    workspace: PyRef<'_, NativeWorkspace>,
    policy: (u64, u64, usize, usize),
) -> PyResult<NativePolicy> {
    let (
        max_read_bytes,
        max_observation_file_bytes,
        max_observation_entries,
        max_observation_store_bytes,
    ) = policy;
    workspace
        .inner
        .set_policy(WorkspacePolicy {
            max_read_bytes,
            max_observation_file_bytes,
            max_observation_entries,
            max_observation_store_bytes,
        })
        .map(convert_policy_to_native)
        .map_err(|error| to_python_error(error.into()))
}

fn convert_policy_to_native(generation: PolicyGeneration<WorkspacePolicy>) -> NativePolicy {
    let policy = generation.policy;
    (
        policy.max_read_bytes,
        policy.max_observation_file_bytes,
        policy.max_observation_entries,
        policy.max_observation_store_bytes,
        generation.generation,
    )
}

pub(super) fn register(module: &Bound<'_, PyModule>) -> PyResult<()> {
    register_exports!(module, classes [], functions [
        create_workspace, close_workspace, is_workspace_closed, get_workspace_revision,
        mark_workspace_changed, get_workspace_policy, set_workspace_policy, recover_workspace,
    ]);
    Ok(())
}
