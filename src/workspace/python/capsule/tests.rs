use std::fs;
use std::ptr::{self, NonNull};
use std::sync::mpsc;
use std::thread;
use std::time::Duration;

use ovid_native_core::{LineRange, Workspace};
use ovid_native_ext::abi::OvidStatus;
use ovid_native_ext::{BorrowedWorkspace, ExtensionError, FileChange};

use crate::workspace::python::capsule::CapsuleTable;
use crate::workspace::python::capsule::entries::run_guarded;
use crate::workspace::read_file;

#[test]
fn capsule_shares_root_revision_and_generations_after_the_table_is_gone() {
    let (_root, workspace) = create_workspace();
    let table = CapsuleTable::new(&workspace);
    let borrowed = borrow(&table);
    drop(table);

    let change = borrowed.mark_file_changed("notes.txt").expect("change");
    let escape = borrowed.mark_file_changed("../escape").expect_err("escape");
    let absolute = borrowed.mark_file_changed("/escape").expect_err("absolute");

    assert_eq!(
        borrowed.get_root().expect("root"),
        workspace.root().to_str().expect("UTF-8 root")
    );
    assert_eq!(
        change,
        FileChange {
            generation: 2,
            revision: 2
        }
    );
    assert_eq!(
        workspace
            .get_file_generation("notes.txt")
            .expect("generation"),
        2
    );
    assert_eq!(
        borrowed.get_revision().expect("revision"),
        workspace.revision()
    );
    assert_eq!(get_error_status(&escape), OvidStatus::PATH);
    assert_eq!(get_error_status(&absolute), OvidStatus::PATH);
    workspace.close();
    let closed = borrowed.mark_file_changed("notes.txt").expect_err("closed");
    assert_eq!(get_error_status(&closed), OvidStatus::CLOSED);
}

#[test]
fn capsule_write_lock_blocks_native_writers_until_release() {
    let (_root, workspace) = create_workspace();
    let table = CapsuleTable::new(&workspace);
    let borrowed = borrow(&table);
    let guard = borrowed.acquire_write_lock().expect("lock");
    let (acquired, receiver) = mpsc::channel();
    let waiter = {
        let workspace = workspace.clone();
        thread::spawn(move || {
            let _guard = workspace.acquire_write_guard().expect("native guard");
            acquired.send(()).expect("send");
        })
    };

    assert!(receiver.recv_timeout(Duration::from_millis(200)).is_err());
    drop(guard);
    receiver
        .recv_timeout(Duration::from_secs(10))
        .expect("native guard after release");
    waiter.join().expect("waiter");
}

#[test]
fn capsule_validates_observed_lines_against_the_ledger() {
    let (root, workspace) = create_workspace();
    fs::write(root.path().join("notes.txt"), "one\ntwo\nthree\n").expect("file");
    let read = read_file(
        &workspace,
        "notes.txt",
        &[LineRange { start: 1, end: 2 }],
        None,
    )
    .expect("read");
    let receipt = read.observation.expect("observation");
    let table = CapsuleTable::new(&workspace);
    let borrowed = borrow(&table);

    let observation = borrowed
        .validate_observed_lines("notes.txt", &receipt.tag, &[1, 2])
        .expect("observed");
    let unseen = borrowed
        .validate_observed_lines("notes.txt", &receipt.tag, &[3])
        .expect_err("unseen");
    fs::write(root.path().join("notes.txt"), "zero\ntwo\nthree\n").expect("rewrite");
    let stale = borrowed
        .validate_observed_lines("notes.txt", &receipt.tag, &[2])
        .expect_err("stale");
    let outside = tempfile::tempdir().expect("outside");
    let outside_path = outside.path().join("notes.txt");
    fs::write(&outside_path, "one\n").expect("outside file");
    let outside_path = outside_path.to_string_lossy();
    let outside_read = read_file(&workspace, &outside_path, &[], None).expect("outside read");
    let outside_tag = outside_read.observation.expect("outside observation").tag;
    let absolute = borrowed
        .validate_observed_lines(&outside_path, &outside_tag, &[1])
        .expect_err("absolute");

    assert_eq!(observation.generation, receipt.generation);
    assert_eq!(observation.content_sha256, receipt.content_sha256);
    assert_eq!(get_error_status(&unseen), OvidStatus::UNSEEN_LINE);
    assert_eq!(get_error_status(&stale), OvidStatus::STALE);
    assert_eq!(get_error_status(&absolute), OvidStatus::PATH);
}

#[test]
fn capsule_entries_reject_invalid_arguments_and_contain_panics() {
    let (_root, workspace) = create_workspace();
    let table = CapsuleTable::new(&workspace);
    let api = table.0;
    let (mut generation, mut revision, mut digest) = (0, 0, [0_u8; 64]);

    // SAFETY: each entry checks its pointers and its text before use.
    let statuses = unsafe {
        [
            (api.retain)(ptr::null_mut()),
            (api.release)(ptr::null_mut()),
            (api.revision)(api.handle, ptr::null_mut()),
            (api.write_lock_acquire)(api.handle, ptr::null_mut()),
            (api.write_lock_release)(api.handle, ptr::null_mut()),
            (api.mark_file_changed)(api.handle, ptr::null(), 4, &mut generation, &mut revision),
            (api.mark_file_changed)(
                api.handle,
                b"\xff".as_ptr(),
                1,
                &mut generation,
                &mut revision,
            ),
            (api.validate_observed_lines)(
                api.handle,
                b"a".as_ptr(),
                1,
                b"ABCD".as_ptr(),
                4,
                ptr::null(),
                1,
                &mut generation,
                &mut digest,
            ),
        ]
    };

    assert_eq!(statuses, [OvidStatus::INVALID_ARGUMENT; 8]);
    assert_eq!(run_guarded(|| panic!("entry panic")), OvidStatus::PANIC);
}

fn create_workspace() -> (tempfile::TempDir, Workspace) {
    let root = tempfile::tempdir().expect("root");
    let workspace = Workspace::new(&root.path().to_string_lossy(), None).expect("workspace");
    (root, workspace)
}

fn borrow(table: &CapsuleTable) -> BorrowedWorkspace {
    // SAFETY: `table` holds a complete v1 table for the duration of the call.
    unsafe { BorrowedWorkspace::from_table(NonNull::from(&table.0)) }.expect("workspace")
}

fn get_error_status(error: &ExtensionError) -> OvidStatus {
    match error {
        ExtensionError::Status { status, .. } => *status,
        _ => OvidStatus::FAILED,
    }
}
