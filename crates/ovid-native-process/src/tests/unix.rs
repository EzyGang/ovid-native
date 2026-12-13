use std::io;
use std::os::unix::process::CommandExt;
use std::process::{Child, Command};
use std::time::Duration;

use crate::{unix, unix_orphans};

#[test]
fn eperm_without_live_member_is_success() {
    let result = unix::map_signal_error(io::Error::from_raw_os_error(libc::EPERM), || false);

    assert!(result.is_ok());
}

#[test]
fn eperm_with_live_member_stays_permission_denied() {
    let error = unix::map_signal_error(io::Error::from_raw_os_error(libc::EPERM), || true)
        .expect_err("a live member should keep the error");

    assert_eq!(error.kind(), io::ErrorKind::PermissionDenied);
}

#[test]
fn esrch_is_success_without_probe() {
    let result = unix::map_signal_error(io::Error::from_raw_os_error(libc::ESRCH), || {
        panic!("the probe should not run for ESRCH")
    });

    assert!(result.is_ok());
}

#[test]
fn other_errors_stay_errors() {
    let error = unix::map_signal_error(io::Error::from_raw_os_error(libc::EINVAL), || false)
        .expect_err("EINVAL should stay an error");

    assert_eq!(error.raw_os_error(), Some(libc::EINVAL));
}

#[test]
fn live_member_check_sees_a_live_group() {
    let (mut child, group) = spawn_sleeper();

    assert!(unix_orphans::has_live_group_member(group));

    child.kill().expect("child should get SIGKILL");
    child.wait().expect("child should be reaped");
}

#[test]
fn stop_group_accepts_a_group_of_zombies() {
    let (mut child, group) = spawn_sleeper();
    // SAFETY: kill takes plain integers. The group leader is a child of this test.
    assert_eq!(unsafe { libc::kill(group, libc::SIGKILL) }, 0);
    let pid = libc::id_t::try_from(group).expect("process ID should fit id_t");
    // SAFETY: siginfo_t holds only integers and pointers, so zero bytes are valid.
    let mut info = unsafe { std::mem::zeroed::<libc::siginfo_t>() };
    // SAFETY: The pointer describes `info`, which lives for the whole call. WNOWAIT keeps the
    // child a zombie.
    let waited = unsafe {
        libc::waitid(
            libc::P_PID,
            pid,
            &raw mut info,
            libc::WEXITED | libc::WNOWAIT,
        )
    };
    assert_eq!(waited, 0, "{}", io::Error::last_os_error());
    #[cfg(target_os = "macos")]
    {
        // SAFETY: killpg takes plain integers. Signal 0 only checks the group.
        assert_eq!(unsafe { libc::killpg(group, 0) }, -1);
        assert_eq!(io::Error::last_os_error().raw_os_error(), Some(libc::EPERM));
    }

    assert!(!unix_orphans::has_live_group_member(group));
    let stopped = unix::stop_group(group, Duration::ZERO);

    child.wait().expect("child should be reaped");
    stopped.expect("a group of zombies should count as stopped");
}

fn spawn_sleeper() -> (Child, i32) {
    let mut command = Command::new("sleep");
    command.arg("30").process_group(0);
    let child = command.spawn().expect("sleep should start");
    let group = i32::try_from(child.id()).expect("process ID should fit i32");
    (child, group)
}
