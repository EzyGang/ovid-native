use std::fs;
use std::path::PathBuf;
use std::process::Command;
use std::thread;
use std::time::{Duration, Instant};

use ovid_native_core::Workspace;
use tempfile::TempDir;

use super::{build_request, create_workspace};
use crate::command::output::OutputArtifact;
use crate::command::{CommandError, execute};

struct DetachedSleeper {
    pid_file: PathBuf,
}

impl Drop for DetachedSleeper {
    fn drop(&mut self) {
        if let Ok(pid) = fs::read_to_string(&self.pid_file) {
            let _ = Command::new("kill").args(["-KILL", pid.trim()]).status();
        }
    }
}

#[test]
fn command_returns_when_a_detached_process_holds_its_output() {
    let forms = [
        ("", " > /dev/null 2>&1 &"),
        ("", " &"),
        ("(nohup ", " > /dev/null 2>&1 & wait)"),
    ];
    for (prefix, suffix) in forms {
        let (_temporary, workspace, _sleeper) = create_sleeper_workspace();
        let started = Instant::now();

        let result = execute(
            &workspace,
            build_request(&build_command(prefix, suffix, "echo done")),
        )
        .expect("command should run");

        assert!(
            started.elapsed() < Duration::from_secs(2),
            "{suffix}: {:?}",
            started.elapsed()
        );
        assert_eq!(result.exit_code, Some(0), "{suffix}: {result:?}");
        assert_eq!(result.tail, "done\n", "{suffix}: {result:?}");
        assert!(!result.timed_out);
    }
}

#[test]
fn command_reports_output_that_a_detached_process_still_holds() {
    let (_temporary, workspace, _sleeper) = create_sleeper_workspace();

    let held = execute(&workspace, build_request(&build_command("", " &", "true")))
        .expect("command should run");
    let closed = execute(&workspace, build_request("echo done")).expect("command should run");

    assert!(held.output_open, "{held:?}");
    assert!(!closed.output_open, "{closed:?}");
}

#[test]
fn command_timeout_returns_when_a_detached_process_holds_its_output() {
    let (_temporary, workspace, _sleeper) = create_sleeper_workspace();
    let mut request = build_request(&build_command("", " &", "sleep 30"));
    request.timeout = Duration::from_secs(1);
    let started = Instant::now();

    let result = execute(&workspace, request).expect("timeout should return a result");

    assert!(result.timed_out, "{result:?}");
    assert_eq!(result.exit_code, None);
    assert!(started.elapsed() < Duration::from_secs(3), "{result:?}");
}

#[test]
fn command_cancellation_ends_the_wait_for_held_output_within_100_ms() {
    let (temporary, workspace, _sleeper) = create_sleeper_workspace();
    let ended = temporary.path().join("shell.ended");
    let request = build_request(&build_command("", " &", ": > shell.ended"));
    let cancellation = request.cancellation.clone();
    let worker = thread::spawn(move || execute(&workspace, request));
    let waited = Instant::now();
    while !ended.exists() && waited.elapsed() < Duration::from_secs(10) {
        thread::sleep(Duration::from_millis(1));
    }

    let cancelled = Instant::now();
    cancellation.cancel();
    let result = worker.join().expect("command worker should join");
    let latency = cancelled.elapsed();

    assert!(ended.exists());
    assert!(matches!(result, Err(CommandError::Cancelled)), "{result:?}");
    assert!(latency <= Duration::from_millis(100), "{latency:?}");
}

#[test]
fn command_cancellation_ends_the_artifact_file_while_a_detached_process_prints() {
    let (temporary, workspace, _sleeper) = create_sleeper_workspace();
    let artifact = temporary.path().join("output.txt");
    let mut request = build_request(
        "python3 -c 'import os, time; from pathlib import Path\n\
         if os.fork(): os._exit(0)\n\
         os.setsid(); Path(\"sleeper.pid\").write_text(str(os.getpid()))\n\
         for _ in range(3000): os.write(1, b\"x\" * 1000); time.sleep(0.01)' &\n\
         sleep 30",
    );
    request.max_output_bytes = 10;
    request.artifact = Some(OutputArtifact {
        path: artifact.clone(),
        max_bytes: 1 << 20,
    });
    let cancellation = request.cancellation.clone();
    let worker = thread::spawn(move || execute(&workspace, request));
    let waited = Instant::now();
    while !artifact.exists() && waited.elapsed() < Duration::from_secs(10) {
        thread::sleep(Duration::from_millis(1));
    }

    cancellation.cancel();
    let result = worker.join().expect("command worker should join");
    let size = fs::metadata(&artifact).expect("artifact").len();
    thread::sleep(Duration::from_millis(200));

    assert!(matches!(result, Err(CommandError::Cancelled)), "{result:?}");
    assert_eq!(fs::metadata(&artifact).expect("artifact").len(), size);
}

fn create_sleeper_workspace() -> (TempDir, Workspace, DetachedSleeper) {
    let (temporary, workspace) = create_workspace();
    let sleeper = DetachedSleeper {
        pid_file: temporary.path().join("sleeper.pid"),
    };
    (temporary, workspace, sleeper)
}

/// Returns a command that starts a sleeper in its own session, waits until the sleeper leaves the
/// process group of the command, and then runs `rest`.
fn build_command(prefix: &str, suffix: &str, rest: &str) -> String {
    format!(
        "{prefix}python3 -c 'import os, time; from pathlib import Path; ready, done = os.pipe()\n\
         if os.fork(): os.close(done); os.read(ready, 1); os._exit(0)\n\
         os.setsid(); Path(\"sleeper.pid\").write_text(str(os.getpid())); os.write(done, b\"x\")\n\
         time.sleep(30)'{suffix}\n\
         wait; {rest}"
    )
}
