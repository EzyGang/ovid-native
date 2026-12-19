use std::sync::mpsc;
use std::thread;
use std::time::Duration;

use crate::{Workspace, WorkspaceError};

#[test]
fn write_guard_blocks_other_writers_until_any_thread_drops_it() {
    let root = tempfile::tempdir().expect("workspace");
    let workspace = Workspace::new(&root.path().to_string_lossy(), None).expect("workspace");
    let guard = workspace.acquire_write_guard().expect("first guard");
    let (acquired, receiver) = mpsc::channel();
    let waiter = {
        let workspace = workspace.clone();
        thread::spawn(move || {
            let _guard = workspace.acquire_write_guard().expect("second guard");
            acquired.send(()).expect("send");
        })
    };

    assert!(receiver.recv_timeout(Duration::from_millis(200)).is_err());
    thread::spawn(move || drop(guard))
        .join()
        .expect("release thread");
    receiver
        .recv_timeout(Duration::from_secs(10))
        .expect("second guard after release");
    waiter.join().expect("waiter");
}

#[cfg(unix)]
#[test]
fn absolute_unix_paths_inside_the_root_become_relative() {
    let parent = tempfile::tempdir().expect("parent");
    let root = parent.path().join("root");
    std::fs::create_dir(&root).expect("root");
    let workspace = Workspace::new(&root.to_string_lossy(), None).expect("workspace");

    let inside = workspace.normalize_path(&format!("{}/src/x.rs", root.display()));
    let directory = workspace.normalize_directory_path(&root.to_string_lossy());
    let outside = workspace.normalize_path(&format!("{}/x.rs", parent.path().display()));

    assert_eq!(inside.expect("inside"), "src/x.rs");
    assert_eq!(directory.expect("root"), ".");
    assert!(matches!(outside, Err(WorkspaceError::Path(message))
        if message.contains(&format!("outside the workspace root {}", root.display()))));
}

#[cfg(windows)]
#[test]
fn absolute_drive_paths_inside_the_root_become_relative() {
    let parent = tempfile::tempdir().expect("parent");
    let root = parent.path().join("root");
    std::fs::create_dir(&root).expect("root");
    let workspace = Workspace::new(&root.to_string_lossy(), None).expect("workspace");
    let verbatim_root = root.canonicalize().expect("canonical root");
    let verbatim = Workspace::new(&verbatim_root.to_string_lossy(), None).expect("workspace");

    let inside = workspace.normalize_path(&format!("{}\\src\\x.rs", root.display()));
    let outside = workspace.normalize_path(&format!("{}\\x.rs", parent.path().display()));
    let verbatim_text = verbatim_root.to_string_lossy();
    let drive_root = verbatim_text
        .strip_prefix(r"\\?\")
        .expect("verbatim drive root");
    let drive_path = verbatim.normalize_path(&format!("{drive_root}\\src\\x.rs"));

    assert_eq!(inside.expect("inside"), "src/x.rs");
    assert_eq!(drive_path.expect("drive path"), "src/x.rs");
    assert!(matches!(outside, Err(WorkspaceError::Path(message))
        if message.contains("outside the workspace root")));
}
