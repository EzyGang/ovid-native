use std::ffi::c_void;
use std::panic::{AssertUnwindSafe, catch_unwind};
use std::sync::Arc;
use std::{slice, str};

use ovid_native_core::{Workspace, WorkspaceWriteGuard};
use ovid_native_ext::abi::OvidStatus;

use crate::workspace::{WorkspaceError, validate_observed_lines};

pub(super) unsafe extern "C" fn retain(handle: *mut c_void) -> OvidStatus {
    // SAFETY: the caller holds a reference to the handle.
    unsafe { change_references(handle, Arc::increment_strong_count) }
}

pub(super) unsafe extern "C" fn release(handle: *mut c_void) -> OvidStatus {
    // SAFETY: the caller holds a reference to the handle and gives it back.
    unsafe { change_references(handle, Arc::decrement_strong_count) }
}

pub(super) unsafe extern "C" fn get_root_utf8(
    handle: *mut c_void,
    out_ptr: *mut *const u8,
    out_len: *mut usize,
) -> OvidStatus {
    run_guarded(|| {
        // SAFETY: the caller holds a reference to the handle.
        let workspace = unsafe { borrow_workspace(handle) }?;
        let root = workspace.root().to_str().ok_or(OvidStatus::PATH)?;
        // SAFETY: the caller passes outputs that are valid for one write.
        unsafe {
            write(out_ptr, root.as_ptr())?;
            write(out_len, root.len())
        }
    })
}

pub(super) unsafe extern "C" fn get_revision(
    handle: *mut c_void,
    out_revision: *mut u64,
) -> OvidStatus {
    run_guarded(|| {
        // SAFETY: the caller holds a reference to the handle.
        let workspace = unsafe { borrow_workspace(handle) }?;
        // SAFETY: the caller passes an output that is valid for one write.
        unsafe { write(out_revision, workspace.revision()) }
    })
}

pub(super) unsafe extern "C" fn mark_file_changed(
    handle: *mut c_void,
    path_ptr: *const u8,
    path_len: usize,
    out_generation: *mut u64,
    out_revision: *mut u64,
) -> OvidStatus {
    run_guarded(|| {
        // SAFETY: the caller holds a handle reference and passes a valid path buffer.
        let (workspace, path) =
            unsafe { (borrow_workspace(handle)?, borrow_text(path_ptr, path_len)?) };
        workspace.ensure_open().map_err(convert_error_to_status)?;
        let path = workspace
            .normalize_contained_path(path)
            .map_err(convert_error_to_status)?;
        let (generation, revision) = workspace
            .mark_file_changed(&path)
            .map_err(convert_error_to_status)?;
        // SAFETY: the caller passes outputs that are valid for one write.
        unsafe {
            write(out_generation, generation)?;
            write(out_revision, revision)
        }
    })
}

pub(super) unsafe extern "C" fn acquire_write_lock(
    handle: *mut c_void,
    out_token: *mut *mut c_void,
) -> OvidStatus {
    run_guarded(|| {
        // SAFETY: the caller holds a reference to the handle.
        let workspace = unsafe { borrow_workspace(handle) }?;
        if out_token.is_null() {
            return Err(OvidStatus::INVALID_ARGUMENT);
        }
        let guard = workspace
            .acquire_write_guard()
            .map_err(convert_error_to_status)?;
        // SAFETY: the output is not null, and the caller makes it valid for one write.
        unsafe { write(out_token, Box::into_raw(Box::new(guard)).cast()) }
    })
}

pub(super) unsafe extern "C" fn release_write_lock(
    handle: *mut c_void,
    token: *mut c_void,
) -> OvidStatus {
    run_guarded(|| {
        // SAFETY: the caller holds a reference to the handle.
        unsafe { borrow_workspace(handle) }?;
        if token.is_null() {
            return Err(OvidStatus::INVALID_ARGUMENT);
        }
        // SAFETY: the token comes from `write_lock_acquire`, and the caller releases it once.
        drop(unsafe { Box::from_raw(token.cast::<WorkspaceWriteGuard>()) });
        Ok(())
    })
}

pub(super) unsafe extern "C" fn validate_lines(
    handle: *mut c_void,
    path_ptr: *const u8,
    path_len: usize,
    tag_ptr: *const u8,
    tag_len: usize,
    lines_ptr: *const u64,
    lines_len: usize,
    out_generation: *mut u64,
    out_content_sha256: *mut [u8; 64],
) -> OvidStatus {
    run_guarded(|| {
        // SAFETY: the caller holds a handle reference and passes valid input buffers.
        let (workspace, path, tag, lines) = unsafe {
            (
                borrow_workspace(handle)?,
                borrow_text(path_ptr, path_len)?,
                borrow_text(tag_ptr, tag_len)?,
                borrow_buffer(lines_ptr, lines_len)?,
            )
        };
        let lines = lines
            .iter()
            .map(|line| usize::try_from(*line))
            .collect::<Result<Vec<_>, _>>()
            .map_err(|_| OvidStatus::INVALID_ARGUMENT)?;
        let path = workspace
            .normalize_contained_path(path)
            .map_err(convert_error_to_status)?;
        let receipt = validate_observed_lines(workspace, &path, tag, &lines)
            .map_err(convert_error_to_status)?;
        let digest = <[u8; 64]>::try_from(receipt.content_sha256.as_bytes())
            .map_err(|_| OvidStatus::FAILED)?;
        // SAFETY: the caller passes outputs that are valid for one write.
        unsafe {
            write(out_generation, receipt.generation)?;
            write(out_content_sha256, digest)
        }
    })
}

/// # Safety
///
/// `handle` must be null or a handle that the caller holds a reference to.
unsafe fn change_references(
    handle: *mut c_void,
    change: unsafe fn(*const Workspace),
) -> OvidStatus {
    run_guarded(|| {
        // SAFETY: the caller holds a reference to the handle.
        unsafe { borrow_workspace(handle) }?;
        // SAFETY: the handle comes from `Arc::into_raw` and has at least one reference.
        unsafe { change(handle.cast_const().cast::<Workspace>()) };
        Ok(())
    })
}

pub(super) fn run_guarded<F>(operation: F) -> OvidStatus
where
    F: FnOnce() -> Result<(), OvidStatus>,
{
    match catch_unwind(AssertUnwindSafe(operation)) {
        Ok(Ok(())) => OvidStatus::OK,
        Ok(Err(status)) => status,
        Err(_) => OvidStatus::PANIC,
    }
}

/// # Safety
///
/// `handle` must be null or a handle that the caller holds a reference to.
unsafe fn borrow_workspace<'a>(handle: *mut c_void) -> Result<&'a Workspace, OvidStatus> {
    // SAFETY: a non-null handle points to a live `Workspace` inside its `Arc`.
    unsafe { handle.cast::<Workspace>().as_ref() }.ok_or(OvidStatus::INVALID_ARGUMENT)
}

/// # Safety
///
/// A non-null `pointer` must be valid for `length` reads of `T`.
unsafe fn borrow_buffer<'a, T>(pointer: *const T, length: usize) -> Result<&'a [T], OvidStatus> {
    if length == 0 {
        return Ok(&[]);
    }
    if pointer.is_null() {
        return Err(OvidStatus::INVALID_ARGUMENT);
    }

    // SAFETY: the pointer is not null, and the caller makes it valid for `length` reads.
    Ok(unsafe { slice::from_raw_parts(pointer, length) })
}

/// # Safety
///
/// A non-null `pointer` must be valid for `length` byte reads.
unsafe fn borrow_text<'a>(pointer: *const u8, length: usize) -> Result<&'a str, OvidStatus> {
    // SAFETY: the caller upholds the contract of `borrow_buffer`.
    let bytes = unsafe { borrow_buffer(pointer, length) }?;
    str::from_utf8(bytes).map_err(|_| OvidStatus::INVALID_ARGUMENT)
}

/// # Safety
///
/// A non-null `out` must be valid for one write of `T`.
unsafe fn write<T>(out: *mut T, value: T) -> Result<(), OvidStatus> {
    if out.is_null() {
        return Err(OvidStatus::INVALID_ARGUMENT);
    }

    // SAFETY: the output is not null, and the caller makes it valid for one write.
    unsafe { out.write(value) };
    Ok(())
}

fn convert_error_to_status<E>(error: E) -> OvidStatus
where
    E: Into<WorkspaceError>,
{
    match error.into() {
        WorkspaceError::Closed => OvidStatus::CLOSED,
        WorkspaceError::Path(_) => OvidStatus::PATH,
        WorkspaceError::Read(_)
        | WorkspaceError::Encoding(_)
        | WorkspaceError::Binary(_)
        | WorkspaceError::Limit(_) => OvidStatus::READ,
        WorkspaceError::Write(_) => OvidStatus::WRITE,
        WorkspaceError::UnseenLine(_) => OvidStatus::UNSEEN_LINE,
        WorkspaceError::ObservedLineChanged(_) => OvidStatus::OBSERVED_LINE_CHANGED,
        WorkspaceError::ObservationNotFound(_)
        | WorkspaceError::ObservationCollision(_)
        | WorkspaceError::Stale(_) => OvidStatus::STALE,
        WorkspaceError::Configuration(_)
        | WorkspaceError::EditMode(_)
        | WorkspaceError::Patch(_)
        | WorkspaceError::HashlineRejected { .. }
        | WorkspaceError::PartialCommit { .. }
        | WorkspaceError::Cancelled
        | WorkspaceError::Deadline => OvidStatus::FAILED,
    }
}
