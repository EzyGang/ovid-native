use std::ffi::c_void;
use std::ptr::{self, NonNull};
use std::sync::atomic::{AtomicBool, AtomicI64, Ordering};

use crate::abi::{ABI_VERSION, OvidStatus, OvidWorkspaceApiV1};
use crate::{BorrowedWorkspace, ExtensionError};

#[derive(Default)]
pub(super) struct FakeWorkspace {
    pub(super) references: AtomicI64,
    pub(super) locked: AtomicBool,
}

/// Builds a table with working references and locks. The other entries fail.
pub(super) fn build_table(workspace: &FakeWorkspace) -> OvidWorkspaceApiV1 {
    OvidWorkspaceApiV1 {
        abi_version: ABI_VERSION,
        struct_size: u32::try_from(size_of::<OvidWorkspaceApiV1>()).expect("table size"),
        handle: ptr::from_ref(workspace).cast_mut().cast(),
        retain,
        release,
        root_utf8: get_root_utf8,
        revision: get_revision,
        mark_file_changed,
        write_lock_acquire: acquire_write_lock,
        write_lock_release: release_write_lock,
        validate_observed_lines,
    }
}

pub(super) fn borrow(api: &OvidWorkspaceApiV1) -> Result<BorrowedWorkspace, ExtensionError> {
    // SAFETY: `api` is a complete v1 table whose handle outlives the borrowed workspace.
    unsafe { BorrowedWorkspace::from_table(NonNull::from(api)) }
}

pub(super) unsafe extern "C" fn get_invalid_root(
    _handle: *mut c_void,
    out_ptr: *mut *const u8,
    out_len: *mut usize,
) -> OvidStatus {
    // SAFETY: the safe API passes valid output locals.
    unsafe {
        out_ptr.write(b"\xff".as_ptr());
        out_len.write(1);
    }
    OvidStatus::OK
}

/// # Safety
///
/// `handle` must point to a live `FakeWorkspace`.
unsafe fn borrow_fake<'a>(handle: *mut c_void) -> &'a FakeWorkspace {
    // SAFETY: the caller passes a handle from `build_table`.
    unsafe { &*handle.cast::<FakeWorkspace>() }
}

unsafe extern "C" fn retain(handle: *mut c_void) -> OvidStatus {
    // SAFETY: every test handle comes from `build_table`.
    unsafe { borrow_fake(handle) }
        .references
        .fetch_add(1, Ordering::SeqCst);
    OvidStatus::OK
}

unsafe extern "C" fn release(handle: *mut c_void) -> OvidStatus {
    // SAFETY: every test handle comes from `build_table`.
    unsafe { borrow_fake(handle) }
        .references
        .fetch_sub(1, Ordering::SeqCst);
    OvidStatus::OK
}

unsafe extern "C" fn get_root_utf8(
    _handle: *mut c_void,
    _out_ptr: *mut *const u8,
    _out_len: *mut usize,
) -> OvidStatus {
    OvidStatus::FAILED
}

unsafe extern "C" fn get_revision(_handle: *mut c_void, _out_revision: *mut u64) -> OvidStatus {
    OvidStatus::FAILED
}

unsafe extern "C" fn mark_file_changed(
    _handle: *mut c_void,
    _path_ptr: *const u8,
    _path_len: usize,
    _out_generation: *mut u64,
    _out_revision: *mut u64,
) -> OvidStatus {
    OvidStatus::FAILED
}

unsafe extern "C" fn acquire_write_lock(
    handle: *mut c_void,
    out_token: *mut *mut c_void,
) -> OvidStatus {
    // SAFETY: every test handle comes from `build_table`.
    if unsafe { borrow_fake(handle) }
        .locked
        .swap(true, Ordering::SeqCst)
    {
        return OvidStatus::WRITE;
    }
    // SAFETY: the safe API passes a valid output local.
    unsafe { out_token.write(handle) };
    OvidStatus::OK
}

unsafe extern "C" fn release_write_lock(handle: *mut c_void, _token: *mut c_void) -> OvidStatus {
    // SAFETY: every test handle comes from `build_table`.
    unsafe { borrow_fake(handle) }
        .locked
        .store(false, Ordering::SeqCst);
    OvidStatus::OK
}

unsafe extern "C" fn validate_observed_lines(
    _handle: *mut c_void,
    _path_ptr: *const u8,
    _path_len: usize,
    _tag_ptr: *const u8,
    _tag_len: usize,
    _lines_ptr: *const u64,
    _lines_len: usize,
    _out_generation: *mut u64,
    _out_content_sha256: *mut [u8; 64],
) -> OvidStatus {
    OvidStatus::FAILED
}
