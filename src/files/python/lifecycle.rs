use ovid_native_core::PolicyGeneration;
use pyo3::prelude::*;

use crate::files::{EditModeSelection, EditPolicy, FilesState, MutationContext};
use crate::python_boundary::register_exports;
use crate::workspace::NativeWorkspace;
use crate::workspace::python::errors::to_python_error;

type NativeEditPolicy = (bool, f64, bool, u64);

#[pyfunction]
fn create_files_state(workspace: &NativeWorkspace) -> FilesState {
    FilesState::new(workspace.inner.clone())
}

#[pyfunction]
fn close_files_state(files: &FilesState) {
    files.close();
}

#[pyfunction]
fn is_files_state_closed(files: &FilesState) -> bool {
    files.workspace().is_closed()
}

#[pyfunction]
fn get_files_edit_mode(files: &FilesState) -> PyResult<EditModeSelection> {
    files.get_edit_mode().map_err(to_python_error)
}

#[pyfunction]
fn set_files_edit_mode(files: &FilesState, mode: &str) -> PyResult<EditModeSelection> {
    files.set_edit_mode(mode).map_err(to_python_error)
}

#[pyfunction]
fn register_files_edit_mode(files: &FilesState, mode: &str) -> PyResult<()> {
    files.register_edit_mode(mode).map_err(to_python_error)
}

#[pyfunction]
#[pyo3(signature = (files, mode=None))]
fn capture_files_mutation(files: &FilesState, mode: Option<String>) -> PyResult<MutationContext> {
    files.capture_mutation(mode).map_err(to_python_error)
}

#[pyfunction]
fn get_files_edit_policy(files: &FilesState) -> PyResult<NativeEditPolicy> {
    files
        .get_edit_policy()
        .map(convert_edit_policy)
        .map_err(to_python_error)
}

#[pyfunction]
fn set_files_edit_policy(
    files: &FilesState,
    policy: (bool, f64, bool),
) -> PyResult<NativeEditPolicy> {
    let (allow_fuzzy_replace, fuzzy_replace_threshold, create_parent_directories) = policy;
    files
        .set_edit_policy(EditPolicy {
            allow_fuzzy_replace,
            fuzzy_replace_threshold,
            create_parent_directories,
        })
        .map(convert_edit_policy)
        .map_err(to_python_error)
}

fn convert_edit_policy(generation: PolicyGeneration<EditPolicy>) -> NativeEditPolicy {
    let policy = generation.policy;
    (
        policy.allow_fuzzy_replace,
        policy.fuzzy_replace_threshold,
        policy.create_parent_directories,
        generation.generation,
    )
}

pub(super) fn register(module: &Bound<'_, PyModule>) -> PyResult<()> {
    register_exports!(module, classes [], functions [
        create_files_state, close_files_state, is_files_state_closed, get_files_edit_mode, set_files_edit_mode,
        register_files_edit_mode, capture_files_mutation, get_files_edit_policy, set_files_edit_policy,
    ]);
    Ok(())
}
