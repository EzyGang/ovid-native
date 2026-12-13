//! The C ABI capsule of `NativeWorkspace`. `ovid_native_ext::abi` defines the contract.
#![deny(unsafe_op_in_unsafe_fn, clippy::undocumented_unsafe_blocks)]

mod entries;
#[cfg(test)]
mod tests;

use std::sync::Arc;

use ovid_native_core::Workspace;
use ovid_native_ext::abi::{ABI_VERSION, CAPSULE_NAME, OvidWorkspaceApiV1};
use pyo3::prelude::*;
use pyo3::types::PyCapsule;

use crate::workspace::python::NativeWorkspace;

use self::entries::{
    acquire_write_lock, get_revision, get_root_utf8, mark_file_changed, release,
    release_write_lock, retain, validate_lines,
};

#[pymethods]
impl NativeWorkspace {
    fn __ovid_capsule__<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyCapsule>> {
        PyCapsule::new_with_value(py, CapsuleTable::new(&self.inner), CAPSULE_NAME)
    }
}

/// The capsule value. Its handle is an `Arc<Workspace>`, and the table owns one reference.
#[repr(transparent)]
struct CapsuleTable(OvidWorkspaceApiV1);

// SAFETY: the handle is an `Arc<Workspace>`, which is `Send`, and every entry is thread-safe.
unsafe impl Send for CapsuleTable {}

impl CapsuleTable {
    fn new(workspace: &Workspace) -> Self {
        Self(OvidWorkspaceApiV1 {
            abi_version: ABI_VERSION,
            struct_size: size_of::<OvidWorkspaceApiV1>() as u32,
            handle: Arc::into_raw(Arc::new(workspace.clone())).cast_mut().cast(),
            retain,
            release,
            root_utf8: get_root_utf8,
            revision: get_revision,
            mark_file_changed,
            write_lock_acquire: acquire_write_lock,
            write_lock_release: release_write_lock,
            validate_observed_lines: validate_lines,
        })
    }
}

impl Drop for CapsuleTable {
    fn drop(&mut self) {
        // SAFETY: the handle comes from `Arc::into_raw`, and the table gives back its reference once.
        unsafe { Arc::decrement_strong_count(self.0.handle.cast_const().cast::<Workspace>()) };
    }
}
