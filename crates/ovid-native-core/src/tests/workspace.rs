use std::sync::mpsc;
use std::thread;
use std::time::Duration;

use crate::Workspace;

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
