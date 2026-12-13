use std::ffi::c_void;
use std::ptr::{self, NonNull};
use std::{slice, str};

use pyo3::prelude::*;
use pyo3::types::PyCapsule;

use crate::ExtensionError;
use crate::abi::{ABI_VERSION, CAPSULE_NAME, OvidStatus, OvidWorkspaceApiV1};

/// One reference to the workspace handle of an `ovid_native` session.
///
/// The value releases its reference on drop. A call takes no Python lock, so you can call it
/// inside `Python::detach`. Calls that wait for the write lock must run without the Python lock.
#[derive(Debug)]
pub struct BorrowedWorkspace {
    api: OvidWorkspaceApiV1,
}

/// The exclusive workspace write lock. Dropping the guard releases the lock.
///
/// The guard holds its own reference to the workspace handle, and any thread can drop it.
#[derive(Debug)]
pub struct WriteLockGuard {
    workspace: BorrowedWorkspace,
    token: NonNull<c_void>,
}

/// The result of [`BorrowedWorkspace::mark_file_changed`].
#[derive(Clone, Copy, Debug, Eq, PartialEq, Hash)]
pub struct FileChange {
    /// The new generation of the file.
    pub generation: u64,
    /// The new workspace revision.
    pub revision: u64,
}

/// The observation that [`BorrowedWorkspace::validate_observed_lines`] confirmed.
#[derive(Clone, Debug, Eq, PartialEq, Hash)]
pub struct Observation {
    /// The file generation at the time of the observation.
    pub generation: u64,
    /// The lowercase hexadecimal SHA-256 digest of the normalized file text.
    pub content_sha256: String,
}

// SAFETY: ABI v1 requires thread-safe entries, and the value owns its handle reference.
unsafe impl Send for BorrowedWorkspace {}

// SAFETY: ABI v1 requires thread-safe entries, and every method takes a shared reference.
unsafe impl Sync for BorrowedWorkspace {}

// SAFETY: ABI v1 lets any thread release a lock token.
unsafe impl Send for WriteLockGuard {}

impl BorrowedWorkspace {
    /// Gets the workspace of `object`, which is the `NativeWorkspace` value of an
    /// `ExtensionWorkspace`.
    ///
    /// Calls `object.__ovid_capsule__()`, then checks the capsule name, the ABI version and the
    /// table size. Returns [`ExtensionError::CapsuleName`], [`ExtensionError::AbiVersion`] or
    /// [`ExtensionError::StructSize`] for an incompatible capsule.
    pub fn from_py(object: &Bound<'_, PyAny>) -> Result<Self, ExtensionError> {
        let capsule = object.call_method0("__ovid_capsule__")?;
        let capsule = capsule
            .cast::<PyCapsule>()
            .map_err(|_| ExtensionError::CapsuleName)?;
        if !capsule.is_valid_checked(Some(CAPSULE_NAME)) {
            return Err(ExtensionError::CapsuleName);
        }
        let table = capsule.pointer_checked(Some(CAPSULE_NAME))?.cast();

        // SAFETY: the capsule name promises a v1 table, and `capsule` keeps it alive for the call.
        unsafe { Self::from_table(table) }
    }

    /// Checks the table at `table`, copies it and adds one reference to its handle.
    ///
    /// # Safety
    ///
    /// `table` must point to a readable table that starts with the `abi_version` and
    /// `struct_size` fields and has at least `struct_size` readable bytes. Each entry in the table
    /// must follow the rules of [`OvidWorkspaceApiV1`].
    pub unsafe fn from_table(table: NonNull<OvidWorkspaceApiV1>) -> Result<Self, ExtensionError> {
        let header = table.as_ptr();
        // SAFETY: the caller guarantees that the two header fields are readable.
        let (found_version, found_size) = unsafe {
            (
                ptr::addr_of!((*header).abi_version).read(),
                ptr::addr_of!((*header).struct_size).read(),
            )
        };
        if found_version != ABI_VERSION {
            return Err(ExtensionError::AbiVersion {
                found: found_version,
            });
        }
        let required = size_of::<OvidWorkspaceApiV1>();
        if (found_size as usize) < required {
            return Err(ExtensionError::StructSize {
                found: found_size,
                required,
            });
        }

        // SAFETY: the size check shows that the table covers every v1 field.
        let api = unsafe { table.read() };
        // SAFETY: the table owns a reference to its handle while the caller keeps it alive.
        check("retain", unsafe { (api.retain)(api.handle) })?;
        Ok(Self { api })
    }

    /// Returns the canonical workspace root.
    pub fn get_root(&self) -> Result<&str, ExtensionError> {
        let mut pointer = ptr::null();
        let mut length = 0;
        // SAFETY: `self` holds a handle reference, and both outputs are valid locals.
        let status = unsafe { (self.api.root_utf8)(self.api.handle, &mut pointer, &mut length) };
        check("root_utf8", status)?;
        let invalid = ExtensionError::InvalidOutput { entry: "root_utf8" };
        if pointer.is_null() {
            return Err(invalid);
        }

        // SAFETY: the entry gave a non-null buffer that stays valid while `self` holds its reference.
        let bytes = unsafe { slice::from_raw_parts(pointer, length) };
        str::from_utf8(bytes).map_err(|_| invalid)
    }

    /// Returns the current workspace revision.
    pub fn get_revision(&self) -> Result<u64, ExtensionError> {
        let mut revision = 0;
        // SAFETY: `self` holds a handle reference, and the output is a valid local.
        check("revision", unsafe {
            (self.api.revision)(self.api.handle, &mut revision)
        })?;
        Ok(revision)
    }

    /// Records a change of the workspace-relative `path` and raises the workspace revision.
    ///
    /// Call it under [`BorrowedWorkspace::acquire_write_lock`] after each write of a workspace
    /// file. The call does not publish a change event. Publish one with the
    /// `WorkspaceChangePublisher` of the `ExtensionWorkspace`.
    pub fn mark_file_changed(&self, path: &str) -> Result<FileChange, ExtensionError> {
        let mut change = FileChange {
            generation: 0,
            revision: 0,
        };
        // SAFETY: `self` holds a handle reference, `path` is a valid buffer, and both outputs
        // are valid locals.
        let status = unsafe {
            (self.api.mark_file_changed)(
                self.api.handle,
                path.as_ptr(),
                path.len(),
                &mut change.generation,
                &mut change.revision,
            )
        };
        check("mark_file_changed", status)?;
        Ok(change)
    }

    /// Blocks until the caller holds the exclusive workspace write lock.
    ///
    /// The lock excludes native writes in this process and in other processes that open the
    /// same root. Do not call it while you hold the Python lock.
    pub fn acquire_write_lock(&self) -> Result<WriteLockGuard, ExtensionError> {
        // SAFETY: `self` holds a handle reference.
        check("retain", unsafe { (self.api.retain)(self.api.handle) })?;
        let workspace = Self { api: self.api };
        let mut token = ptr::null_mut();
        // SAFETY: `workspace` holds a handle reference, and the output is a valid local.
        let status = unsafe { (self.api.write_lock_acquire)(self.api.handle, &mut token) };
        check("write_lock_acquire", status)?;
        let token = NonNull::new(token).ok_or(ExtensionError::InvalidOutput {
            entry: "write_lock_acquire",
        })?;
        Ok(WriteLockGuard { workspace, token })
    }

    /// Checks that a reader saw each of `lines` in the current content of `path` under `tag`.
    ///
    /// `lines` holds one-based line numbers. Call it under
    /// [`BorrowedWorkspace::acquire_write_lock`] before an edit that depends on what the reader
    /// saw.
    pub fn validate_observed_lines(
        &self,
        path: &str,
        tag: &str,
        lines: &[u64],
    ) -> Result<Observation, ExtensionError> {
        let mut generation = 0;
        let mut digest = [0_u8; 64];
        // SAFETY: `self` holds a handle reference, every input is a valid buffer, and both outputs
        // are valid locals.
        let status = unsafe {
            (self.api.validate_observed_lines)(
                self.api.handle,
                path.as_ptr(),
                path.len(),
                tag.as_ptr(),
                tag.len(),
                lines.as_ptr(),
                lines.len(),
                &mut generation,
                &mut digest,
            )
        };
        check("validate_observed_lines", status)?;
        let content_sha256 =
            str::from_utf8(&digest).map_err(|_| ExtensionError::InvalidOutput {
                entry: "validate_observed_lines",
            })?;
        Ok(Observation {
            generation,
            content_sha256: content_sha256.to_owned(),
        })
    }
}

fn check(entry: &'static str, status: OvidStatus) -> Result<(), ExtensionError> {
    if status != OvidStatus::OK {
        return Err(ExtensionError::Status { entry, status });
    }

    Ok(())
}

impl Drop for BorrowedWorkspace {
    fn drop(&mut self) {
        // SAFETY: `self` owns one handle reference and gives it back once.
        let _ = unsafe { (self.api.release)(self.api.handle) };
    }
}

impl Drop for WriteLockGuard {
    fn drop(&mut self) {
        let api = self.workspace.api;
        // SAFETY: the token came from `write_lock_acquire` for this handle and is released once.
        let _ = unsafe { (api.write_lock_release)(api.handle, self.token.as_ptr()) };
    }
}
