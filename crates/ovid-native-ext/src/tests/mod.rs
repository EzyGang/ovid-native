mod fake;

use std::ptr::NonNull;
use std::sync::atomic::Ordering;

use crate::abi::{ABI_VERSION, OvidStatus, OvidWorkspaceApiV1};
use crate::{BorrowedWorkspace, ExtensionError, FileChange, Observation};

use self::fake::{FakeWorkspace, borrow, build_table, get_invalid_root};

#[repr(C)]
struct LargerTable {
    api: OvidWorkspaceApiV1,
    later_field: u64,
}

#[test]
fn from_table_rejects_another_abi_version_without_a_reference() {
    let workspace = FakeWorkspace::default();
    let mut api = build_table(&workspace);
    api.abi_version = ABI_VERSION + 1;

    let error = borrow(&api).expect_err("other ABI version");

    assert!(matches!(error, ExtensionError::AbiVersion { found: 2 }));
    assert_eq!(workspace.references.load(Ordering::SeqCst), 0);
}

#[test]
fn from_table_rejects_a_smaller_table_without_a_reference() {
    let workspace = FakeWorkspace::default();
    let mut api = build_table(&workspace);
    api.struct_size -= 8;

    let error = borrow(&api).expect_err("smaller table");

    let required = size_of::<OvidWorkspaceApiV1>();
    assert!(
        matches!(error, ExtensionError::StructSize { found, required: expected } if found as usize == required - 8 && expected == required)
    );
    assert_eq!(workspace.references.load(Ordering::SeqCst), 0);
}

#[test]
fn from_table_accepts_a_larger_table_and_balances_references() {
    let workspace = FakeWorkspace::default();
    let mut larger = LargerTable {
        api: build_table(&workspace),
        later_field: 0,
    };
    larger.api.struct_size = u32::try_from(size_of::<LargerTable>()).expect("table size");

    // SAFETY: `larger` starts with a complete v1 table and has `struct_size` readable bytes.
    let borrowed = unsafe { BorrowedWorkspace::from_table(NonNull::from(&larger).cast()) }
        .expect("larger table");

    assert_eq!(workspace.references.load(Ordering::SeqCst), 1);
    drop(borrowed);
    assert_eq!(workspace.references.load(Ordering::SeqCst), 0);
    assert_eq!(larger.later_field, 0);
}

#[test]
fn safe_api_forwards_entries_and_maps_failure_statuses() {
    let workspace = FakeWorkspace::default();
    workspace.revision.store(1, Ordering::SeqCst);
    let api = build_table(&workspace);
    let borrowed = borrow(&api).expect("workspace");

    assert_eq!(borrowed.get_root().expect("root"), "/workspace");
    assert_eq!(
        borrowed.mark_file_changed("notes.txt").expect("change"),
        FileChange {
            generation: 2,
            revision: 2
        }
    );
    assert_eq!(borrowed.get_revision().expect("revision"), 2);
    let escape = borrowed.mark_file_changed("../escape").expect_err("escape");
    assert!(matches!(
        escape,
        ExtensionError::Status {
            entry: "mark_file_changed",
            status: OvidStatus::PATH
        }
    ));
    assert_eq!(
        escape.to_string(),
        "workspace mark_file_changed failed: invalid workspace path"
    );
    assert_eq!(
        borrowed
            .validate_observed_lines("notes.txt", "ABCD", &[1, 2])
            .expect("observed"),
        Observation {
            generation: 3,
            content_sha256: "a".repeat(64)
        }
    );
    let unseen = borrowed
        .validate_observed_lines("notes.txt", "ABCD", &[3])
        .expect_err("unseen");
    assert!(matches!(
        unseen,
        ExtensionError::Status {
            status: OvidStatus::UNSEEN_LINE,
            ..
        }
    ));
}

#[test]
fn write_lock_guard_holds_a_reference_and_releases_on_drop() {
    let workspace = FakeWorkspace::default();
    let api = build_table(&workspace);
    let borrowed = borrow(&api).expect("workspace");

    let guard = borrowed.acquire_write_lock().expect("lock");
    let blocked = borrowed.acquire_write_lock().expect_err("second lock");

    assert!(workspace.locked.load(Ordering::SeqCst));
    assert_eq!(workspace.references.load(Ordering::SeqCst), 2);
    assert!(matches!(
        blocked,
        ExtensionError::Status {
            entry: "write_lock_acquire",
            status: OvidStatus::WRITE
        }
    ));
    drop(guard);
    assert!(!workspace.locked.load(Ordering::SeqCst));
    assert_eq!(workspace.references.load(Ordering::SeqCst), 1);
}

#[test]
fn invalid_root_output_and_unknown_statuses_are_errors() {
    let workspace = FakeWorkspace::default();
    let mut api = build_table(&workspace);
    api.root_utf8 = get_invalid_root;
    let borrowed = borrow(&api).expect("workspace");

    let error = borrowed.get_root().expect_err("invalid root");

    assert!(matches!(
        error,
        ExtensionError::InvalidOutput { entry: "root_utf8" }
    ));
    assert_eq!(OvidStatus(99).to_string(), "unknown status 99");
}
