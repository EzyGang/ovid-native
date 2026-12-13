use std::sync::Arc;

use ovid_native_core::PolicyGeneration;
use pyo3::prelude::*;

use crate::files::python::{NativeFilesState, NativeWorkspaceMutation};
use crate::files::{EditPolicy, FilesState};
use crate::python_boundary::register_exports;
use crate::workspace::NativeWorkspace;
use crate::workspace::python::errors::to_python_error;

type NativeEditPolicy = (bool, f64, bool, u64);

#[pyfunction]
fn create_files_state(workspace: PyRef<'_, NativeWorkspace>) -> NativeFilesState {
    NativeFilesState {
        inner: Arc::new(FilesState::new(workspace.inner.clone())),
    }
}

#[pyfunction]
fn close_files_state(files: PyRef<'_, NativeFilesState>) {
    files.inner.close();
}

#[pyfunction]
fn is_files_state_closed(files: PyRef<'_, NativeFilesState>) -> bool {
    files.inner.workspace().is_closed()
}

#[pyfunction]
fn get_files_edit_mode(files: PyRef<'_, NativeFilesState>) -> PyResult<(String, u64)> {
    let selection = files.inner.get_edit_mode().map_err(to_python_error)?;
    Ok((selection.mode, selection.generation))
}

#[pyfunction]
fn set_files_edit_mode(
    files: PyRef<'_, NativeFilesState>,
    mode: String,
) -> PyResult<(String, u64)> {
    let selection = files.inner.set_edit_mode(&mode).map_err(to_python_error)?;
    Ok((selection.mode, selection.generation))
}

#[pyfunction]
fn register_files_edit_mode(files: PyRef<'_, NativeFilesState>, mode: String) -> PyResult<()> {
    files
        .inner
        .register_edit_mode(&mode)
        .map_err(to_python_error)
}

#[pyfunction]
#[pyo3(signature = (files, mode=None))]
fn capture_files_mutation(
    files: PyRef<'_, NativeFilesState>,
    mode: Option<String>,
) -> PyResult<NativeWorkspaceMutation> {
    files
        .inner
        .capture_mutation(mode)
        .map(|context| NativeWorkspaceMutation { context })
        .map_err(to_python_error)
}

#[pyfunction]
fn get_files_edit_policy(files: PyRef<'_, NativeFilesState>) -> PyResult<NativeEditPolicy> {
    let generation = files.inner.get_edit_policy().map_err(to_python_error)?;
    Ok(convert_edit_policy_to_native(generation))
}

#[pyfunction]
fn set_files_edit_policy(
    files: PyRef<'_, NativeFilesState>,
    policy: (bool, f64, bool),
) -> PyResult<NativeEditPolicy> {
    let (allow_fuzzy_replace, fuzzy_replace_threshold, create_parent_directories) = policy;
    files
        .inner
        .set_edit_policy(EditPolicy {
            allow_fuzzy_replace,
            fuzzy_replace_threshold,
            create_parent_directories,
        })
        .map(convert_edit_policy_to_native)
        .map_err(to_python_error)
}

fn convert_edit_policy_to_native(generation: PolicyGeneration<EditPolicy>) -> NativeEditPolicy {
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
