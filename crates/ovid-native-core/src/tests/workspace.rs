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
fn absolute_unix_paths_become_relative_inside_the_root_and_stay_absolute_outside() {
    let parent = tempfile::tempdir().expect("parent");
    let root = parent.path().join("root");
    std::fs::create_dir(&root).expect("root");
    let workspace = Workspace::new(&root.to_string_lossy(), None).expect("workspace");
    let parent = parent.path().display();

    let inside = workspace.normalize_path(&format!("{}/src/../x.rs", root.display()));
    let directory = workspace.normalize_directory_path(&root.to_string_lossy());
    let outside = workspace.normalize_path(&format!("{parent}/root/./../x.rs"));
    let strict = workspace.normalize_contained_path(&format!("{parent}/x.rs"));
    let escape = workspace.normalize_path("../x.rs");

    assert_eq!(inside.expect("inside"), "x.rs");
    assert_eq!(directory.expect("root"), ".");
    assert_eq!(outside.expect("outside"), format!("{parent}/x.rs"));
    assert!(matches!(strict, Err(WorkspaceError::Path(message))
        if message.contains(&format!("outside the workspace root {}", root.display()))));
    assert!(
        matches!(escape, Err(WorkspaceError::Path(message)) if message.contains("remain relative"))
    );
}

#[cfg(unix)]
#[test]
fn absolute_paths_outside_the_root_resolve_through_symlinks() {
    use std::path::Path;

    use crate::{resolve_contained_directory, resolve_contained_file, resolve_new_file};

    let parent = tempfile::tempdir().expect("parent");
    let root = parent.path().join("root");
    let outside = parent.path().join("outside");
    std::fs::create_dir(&root).expect("root");
    std::fs::create_dir(&outside).expect("outside");
    std::fs::write(outside.join("notes.txt"), "notes").expect("file");
    std::os::unix::fs::symlink(&outside, parent.path().join("link")).expect("link");
    let link = parent.path().join("link").display().to_string();
    let canonical = outside.canonicalize().expect("canonical outside");

    let file = resolve_contained_file(&root, &format!("{link}/notes.txt"));
    let directory = resolve_contained_directory(&root, &link);
    let not_directory = resolve_contained_directory(&root, &format!("{link}/notes.txt"));
    let created = resolve_new_file(&root, &format!("{link}/new.txt"), false);
    let existing = resolve_new_file(&root, &format!("{link}/notes.txt"), false);
    let orphan = resolve_new_file(&root, &format!("{link}/missing/new.txt"), false);
    let parented = resolve_new_file(&root, &format!("{link}/missing/new.txt"), true);
    let under_file = resolve_new_file(&root, &format!("{link}/notes.txt/new.txt"), true);

    assert_eq!(file.expect("file"), canonical.join("notes.txt"));
    assert_eq!(directory.expect("directory"), canonical);
    assert!(
        matches!(not_directory, Err(WorkspaceError::Path(message)) if message.contains("not a directory"))
    );
    assert_eq!(created.expect("created"), Path::new(&link).join("new.txt"));
    assert!(
        matches!(existing, Err(WorkspaceError::Write(message)) if message.contains("already exists"))
    );
    assert!(
        matches!(orphan, Err(WorkspaceError::Path(message)) if message.contains("does not exist"))
    );
    assert_eq!(
        parented.expect("parented"),
        Path::new(&link).join("missing/new.txt")
    );
    assert!(
        matches!(under_file, Err(WorkspaceError::Path(message)) if message.contains("not a directory"))
    );
}

#[cfg(windows)]
#[test]
fn absolute_drive_paths_become_relative_inside_the_root_and_stay_absolute_outside() {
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
    assert_eq!(
        outside.expect("outside"),
        format!("{}/x.rs", parent.path().display()).replace('\\', "/")
    );
}
