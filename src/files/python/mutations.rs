use ovid_native_core::Workspace;
use pyo3::prelude::*;

use crate::files::file_mutations::{delete_text_file, move_text_file, write_text_file};
use crate::files::hashline::types::{HashlineOperation, HashlineSection};
use crate::files::patch::{
    apply_patch_operations, list_patch_paths, parse_apply_patch, parse_structured_patch,
};
use crate::files::replace::replace_text;
use crate::files::{FilesState, MutationContext};
use crate::python_boundary::{NativeCancellation, register_exports};
use crate::workspace::python::errors::to_python_error;
use crate::workspace::{EditResult, WorkspaceError};

type NativeHashlineOperation = (
    String,
    Option<usize>,
    Option<String>,
    Option<usize>,
    Option<String>,
    Vec<String>,
    Option<String>,
    Option<String>,
);
type NativeHashlineSection = (String, String, Vec<NativeHashlineOperation>);

/// Runs a write that needs no edit mode, with the policies of this moment.
fn run_write<F>(
    py: Python<'_>,
    files: &FilesState,
    cancellation: &NativeCancellation,
    operation: F,
) -> PyResult<EditResult>
where
    F: FnOnce(&Workspace, &MutationContext) -> Result<EditResult, WorkspaceError> + Send,
{
    let cancellation = cancellation.token();
    py.detach(|| {
        let workspace = files.workspace();
        let context = MutationContext::write(
            workspace.get_policy()?,
            files.get_edit_policy()?,
            cancellation,
        );
        operation(workspace, &context)
    })
    .map_err(to_python_error)
}

/// Runs an edit with the captured mode and policies of `mutation`.
fn run_edit<F>(
    py: Python<'_>,
    mutation: &MutationContext,
    cancellation: &NativeCancellation,
    operation: F,
) -> PyResult<EditResult>
where
    F: FnOnce(&MutationContext) -> Result<EditResult, WorkspaceError> + Send,
{
    let context = MutationContext {
        cancellation: cancellation.token(),
        ..mutation.clone()
    };
    py.detach(|| operation(&context)).map_err(to_python_error)
}

#[pyfunction]
fn write_workspace_file(
    py: Python<'_>,
    files: &FilesState,
    path: &str,
    content: &str,
    cancellation: &NativeCancellation,
) -> PyResult<EditResult> {
    run_write(py, files, cancellation, |workspace, context| {
        write_text_file(workspace, path, content, context)
    })
}

#[pyfunction]
fn delete_workspace_file(
    py: Python<'_>,
    files: &FilesState,
    path: &str,
    cancellation: &NativeCancellation,
) -> PyResult<EditResult> {
    run_write(py, files, cancellation, |workspace, context| {
        delete_text_file(workspace, path, context)
    })
}

#[pyfunction]
fn move_workspace_file(
    py: Python<'_>,
    files: &FilesState,
    path: &str,
    destination: &str,
    cancellation: &NativeCancellation,
) -> PyResult<EditResult> {
    run_write(py, files, cancellation, |workspace, context| {
        move_text_file(workspace, path, destination, context)
    })
}

#[pyfunction]
fn replace_workspace_text(
    py: Python<'_>,
    files: &FilesState,
    mutation: &MutationContext,
    path: &str,
    replacement: (String, String, bool),
    cancellation: &NativeCancellation,
) -> PyResult<EditResult> {
    let (old, new, replace_all) = replacement;
    run_edit(py, mutation, cancellation, |context| {
        replace_text(files.workspace(), path, &old, &new, replace_all, context)
    })
}

#[pyfunction]
fn patch_workspace_file(
    py: Python<'_>,
    files: &FilesState,
    mutation: &MutationContext,
    path: &str,
    edits: Vec<(String, Option<String>, Option<String>)>,
    cancellation: &NativeCancellation,
) -> PyResult<EditResult> {
    run_edit(py, mutation, cancellation, |context| {
        let operations = parse_structured_patch(path, &edits)?;
        apply_patch_operations(files.workspace(), &operations, context, "patch")
    })
}

#[pyfunction]
fn apply_workspace_patch(
    py: Python<'_>,
    files: &FilesState,
    mutation: &MutationContext,
    input: &str,
    cancellation: &NativeCancellation,
) -> PyResult<EditResult> {
    run_edit(py, mutation, cancellation, |context| {
        let operations = parse_apply_patch(input)?;
        apply_patch_operations(files.workspace(), &operations, context, "apply_patch")
    })
}

#[pyfunction]
fn list_workspace_patch_paths(py: Python<'_>, input: &str) -> PyResult<Vec<String>> {
    py.detach(|| list_patch_paths(input))
        .map_err(to_python_error)
}

#[pyfunction]
fn apply_workspace_hashline(
    py: Python<'_>,
    files: &FilesState,
    mutation: &MutationContext,
    sections: Vec<NativeHashlineSection>,
    cancellation: &NativeCancellation,
) -> PyResult<EditResult> {
    let sections = sections
        .into_iter()
        .map(|(path, tag, operations)| HashlineSection {
            path,
            tag,
            operations: operations.into_iter().map(Into::into).collect(),
        })
        .collect::<Vec<_>>();
    run_edit(py, mutation, cancellation, |context| {
        files.apply_hashline(&sections, context)
    })
}

impl From<NativeHashlineOperation> for HashlineOperation {
    fn from(operation: NativeHashlineOperation) -> Self {
        let (kind, start, start_hash, end, end_hash, body, register, destination) = operation;
        Self {
            kind,
            start,
            start_hash,
            end,
            end_hash,
            body,
            register,
            destination,
        }
    }
}

pub(super) fn register(module: &Bound<'_, PyModule>) -> PyResult<()> {
    register_exports!(module, classes [], functions [
        write_workspace_file, delete_workspace_file, move_workspace_file, replace_workspace_text,
        patch_workspace_file, apply_workspace_patch, list_workspace_patch_paths, apply_workspace_hashline,
    ]);
    Ok(())
}
