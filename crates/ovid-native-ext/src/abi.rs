//! The C ABI of the workspace capsule.
//!
//! `NativeWorkspace.__ovid_capsule__()` returns a new capsule named [`CAPSULE_NAME`]. The capsule
//! pointer points to an [`OvidWorkspaceApiV1`] table. The table and the capsule own one reference
//! to the workspace handle. The capsule releases that reference when Python destroys it.
//!
//! These rules keep the ABI stable:
//!
//! - Every table version starts with `abi_version` and `struct_size`, both `u32`.
//! - A compatible revision only appends fields and increases `struct_size`.
//! - A consumer checks that `struct_size` covers each field that it reads.
//! - A breaking change uses a new capsule name and a new `abi_version`.

use std::ffi::{CStr, c_void};
use std::fmt;

/// The name of the workspace capsule.
pub const CAPSULE_NAME: &CStr = c"ovid_native.workspace.v1";

/// The value of [`OvidWorkspaceApiV1::abi_version`].
pub const ABI_VERSION: u32 = 1;

/// The result of one capsule entry.
///
/// A later compatible revision can add values. A consumer treats each unknown value as a failure.
#[repr(transparent)]
#[must_use]
#[derive(Clone, Copy, Debug, Eq, PartialEq, Hash)]
pub struct OvidStatus(pub i32);

/// Version 1 of the workspace function table.
///
/// These rules apply to every entry:
///
/// - The pointer is not null, and any thread can call it.
/// - It returns an [`OvidStatus`] and never unwinds. It catches each panic and returns
///   [`OvidStatus::PANIC`].
/// - `handle` is the handle of the table, and the caller holds a reference to it.
/// - Each text argument is a UTF-8 byte buffer and its length in bytes, without a NUL terminator.
/// - Each output pointer is valid for one write. The outputs are unspecified after a failure.
#[repr(C)]
#[derive(Clone, Copy, Debug)]
pub struct OvidWorkspaceApiV1 {
    /// Always [`ABI_VERSION`].
    pub abi_version: u32,
    /// The size of the table in bytes. It is at least the size of this structure.
    pub struct_size: u32,
    /// The opaque workspace handle.
    pub handle: *mut c_void,
    /// Adds one reference to `handle`.
    pub retain: unsafe extern "C" fn(handle: *mut c_void) -> OvidStatus,
    /// Removes one reference from `handle`. The handle is invalid after its last reference.
    pub release: unsafe extern "C" fn(handle: *mut c_void) -> OvidStatus,
    /// Writes the address and the byte length of the canonical workspace root in UTF-8.
    ///
    /// The bytes stay valid while the caller holds a reference to `handle`.
    pub root_utf8: unsafe extern "C" fn(
        handle: *mut c_void,
        out_ptr: *mut *const u8,
        out_len: *mut usize,
    ) -> OvidStatus,
    /// Writes the current workspace revision.
    pub revision: unsafe extern "C" fn(handle: *mut c_void, out_revision: *mut u64) -> OvidStatus,
    /// Records a change of one workspace-relative path.
    ///
    /// Writes the new file generation and the new workspace revision. Call it under the write
    /// lock after each write of a workspace file.
    pub mark_file_changed: unsafe extern "C" fn(
        handle: *mut c_void,
        path_ptr: *const u8,
        path_len: usize,
        out_generation: *mut u64,
        out_revision: *mut u64,
    ) -> OvidStatus,
    /// Blocks until the caller holds the exclusive write lock, then writes a lock token.
    ///
    /// The lock excludes the native writes of every session in this process and in other
    /// processes that open the same root.
    pub write_lock_acquire:
        unsafe extern "C" fn(handle: *mut c_void, out_token: *mut *mut c_void) -> OvidStatus,
    /// Releases the write lock of `token`. Any thread can release a token. Release each token once.
    pub write_lock_release:
        unsafe extern "C" fn(handle: *mut c_void, token: *mut c_void) -> OvidStatus,
    /// Checks that a reader saw each line of the current file content under the observation tag.
    ///
    /// `lines_ptr` and `lines_len` give one-based line numbers. `lines_ptr` can be null when
    /// `lines_len` is zero. On success, the entry writes the file generation of the observation
    /// and the 64 lowercase hexadecimal characters of the SHA-256 digest of the normalized text.
    pub validate_observed_lines: unsafe extern "C" fn(
        handle: *mut c_void,
        path_ptr: *const u8,
        path_len: usize,
        tag_ptr: *const u8,
        tag_len: usize,
        lines_ptr: *const u64,
        lines_len: usize,
        out_generation: *mut u64,
        out_content_sha256: *mut [u8; 64],
    ) -> OvidStatus,
}

impl OvidStatus {
    /// The entry completed.
    pub const OK: Self = Self(0);
    /// The entry stopped because of an internal panic.
    pub const PANIC: Self = Self(1);
    /// A pointer is null, a text is not UTF-8, or a line number does not fit in `usize`.
    pub const INVALID_ARGUMENT: Self = Self(2);
    /// The workspace is closed.
    pub const CLOSED: Self = Self(3);
    /// A path is not workspace-relative, resolves outside the workspace, or is not UTF-8.
    pub const PATH: Self = Self(4);
    /// A file cannot be read, is not UTF-8 text, or exceeds the observation limit.
    pub const READ: Self = Self(5);
    /// The write lock failed.
    pub const WRITE: Self = Self(6);
    /// The reader did not see a requested line.
    pub const UNSEEN_LINE: Self = Self(7);
    /// An observed line changed or no longer exists.
    pub const OBSERVED_LINE_CHANGED: Self = Self(8);
    /// The observation tag does not identify the current file content.
    pub const STALE: Self = Self(9);
    /// Another workspace failure.
    pub const FAILED: Self = Self(10);
}

impl fmt::Display for OvidStatus {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        let name = match *self {
            Self::OK => "ok",
            Self::PANIC => "panic",
            Self::INVALID_ARGUMENT => "invalid argument",
            Self::CLOSED => "workspace is closed",
            Self::PATH => "invalid workspace path",
            Self::READ => "read failed",
            Self::WRITE => "write lock failed",
            Self::UNSEEN_LINE => "line was not observed",
            Self::OBSERVED_LINE_CHANGED => "observed line changed",
            Self::STALE => "observation is stale",
            Self::FAILED => "workspace operation failed",
            Self(value) => return write!(formatter, "unknown status {value}"),
        };
        formatter.write_str(name)
    }
}
