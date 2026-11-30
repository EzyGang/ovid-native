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
fn workspace_create(root: String, state_dir: Option<PathBuf>) -> PyResult<NativeWorkspace> {
    Workspace::new(&root, state_dir)
        .map(NativeWorkspace::new)
        .map_err(|error| to_python_error(error.into()))
}

#[pyfunction]
fn workspace_recover(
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
fn workspace_close(workspace: PyRef<'_, NativeWorkspace>) {
    workspace.inner.close();
}

#[pyfunction]
fn workspace_is_closed(workspace: PyRef<'_, NativeWorkspace>) -> bool {
    workspace.inner.is_closed()
}

#[pyfunction]
fn workspace_revision(workspace: PyRef<'_, NativeWorkspace>) -> u64 {
    workspace.inner.revision()
}

#[pyfunction]
fn workspace_policy(workspace: PyRef<'_, NativeWorkspace>) -> PyResult<NativePolicy> {
    workspace
        .inner
        .policy()
        .map(policy_to_native)
        .map_err(|error| to_python_error(error.into()))
}

#[pyfunction]
fn workspace_set_policy(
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
        .map(policy_to_native)
        .map_err(|error| to_python_error(error.into()))
}

fn policy_to_native(generation: PolicyGeneration<WorkspacePolicy>) -> NativePolicy {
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
        workspace_create, workspace_close, workspace_is_closed, workspace_revision,
        workspace_policy, workspace_set_policy, workspace_recover,
    ]);
    Ok(())
}
