use std::ffi::c_void;
use std::ptr::{self, NonNull};
use std::slice;
use std::sync::atomic::{AtomicBool, AtomicI64, AtomicU64, Ordering};

use crate::abi::{ABI_VERSION, OvidStatus, OvidWorkspaceApiV1};
use crate::{BorrowedWorkspace, ExtensionError};

#[derive(Default)]
pub(super) struct FakeWorkspace {
    pub(super) references: AtomicI64,
    pub(super) locked: AtomicBool,
    pub(super) revision: AtomicU64,
}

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

/// # Safety
///
/// `pointer` must be valid for `length` bytes of UTF-8.
unsafe fn borrow_text<'a>(pointer: *const u8, length: usize) -> &'a str {
    // SAFETY: the caller passes a valid UTF-8 buffer.
    unsafe { str::from_utf8_unchecked(slice::from_raw_parts(pointer, length)) }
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
    out_ptr: *mut *const u8,
    out_len: *mut usize,
) -> OvidStatus {
    // SAFETY: the safe API passes valid output locals.
    unsafe {
        out_ptr.write("/workspace".as_ptr());
        out_len.write("/workspace".len());
    }
    OvidStatus::OK
}

unsafe extern "C" fn get_revision(handle: *mut c_void, out_revision: *mut u64) -> OvidStatus {
    // SAFETY: the handle comes from `build_table`, and the safe API passes a valid output local.
    unsafe { out_revision.write(borrow_fake(handle).revision.load(Ordering::SeqCst)) };
    OvidStatus::OK
}

unsafe extern "C" fn mark_file_changed(
    handle: *mut c_void,
    path_ptr: *const u8,
    path_len: usize,
    out_generation: *mut u64,
    out_revision: *mut u64,
) -> OvidStatus {
    // SAFETY: the safe API passes a valid UTF-8 path.
    if unsafe { borrow_text(path_ptr, path_len) }.starts_with("..") {
        return OvidStatus::PATH;
    }
    // SAFETY: the handle comes from `build_table`, and the safe API passes valid output locals.
    unsafe {
        let revision = borrow_fake(handle).revision.fetch_add(1, Ordering::SeqCst) + 1;
        out_generation.write(2);
        out_revision.write(revision);
    }
    OvidStatus::OK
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
    tag_ptr: *const u8,
    tag_len: usize,
    lines_ptr: *const u64,
    lines_len: usize,
    out_generation: *mut u64,
    out_content_sha256: *mut [u8; 64],
) -> OvidStatus {
    // SAFETY: the safe API passes a valid tag and a valid line buffer.
    let (tag, lines) = unsafe {
        (
            borrow_text(tag_ptr, tag_len),
            slice::from_raw_parts(lines_ptr, lines_len),
        )
    };
    if tag != "ABCD" || lines != [1, 2] {
        return OvidStatus::UNSEEN_LINE;
    }
    // SAFETY: the safe API passes valid output locals.
    unsafe {
        out_generation.write(3);
        out_content_sha256.write([b'a'; 64]);
    }
    OvidStatus::OK
}
