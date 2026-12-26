use std::thread;
use std::time::{Duration, Instant};

use ovid_native_core::Workspace;
use tempfile::TempDir;

use super::build_request;
use crate::command::jobs::{
    CommandJobLimits, CommandJobRegistry, CommandJobRequest, CommandJobSignal, CommandJobStatus,
};
use crate::command::{CommandCancellation, CommandError, execute};

/// The shell and its coprocess each wait in a system call for the output of the other one.
const BLOCKED: &str =
    "echo before; coproc { read -r a; read -r b; }; read -r c <&\"${COPROC[0]}\"; echo after";

#[test]
fn commands_run_after_more_blocked_shells_than_runtime_workers() {
    let (_temporary, workspace) = create_workspace();
    let shells = thread::available_parallelism().map_or(1, usize::from) + 1;
    let blocked: Vec<_> = (0..shells)
        .map(|_| {
            let request = build_request(BLOCKED);
            let cancellation = request.cancellation.clone();
            let workspace = workspace.clone();
            (
                cancellation,
                thread::spawn(move || execute(&workspace, request)),
            )
        })
        .collect();
    thread::sleep(Duration::from_millis(500));

    let cancelled = Instant::now();
    for (cancellation, _) in &blocked {
        cancellation.cancel();
    }
    let results: Vec<_> = blocked
        .into_iter()
        .map(|(_, worker)| worker.join().expect("command worker should join"))
        .collect();
    let latency = cancelled.elapsed();
    let mut request = build_request("read -r a < <(echo done); echo \"$a\"");
    request.timeout = Duration::from_secs(10);
    let next = execute(&workspace, request).expect("command should run");

    assert!(
        results
            .iter()
            .all(|result| matches!(result, Err(CommandError::Cancelled))),
        "{results:?}"
    );
    assert!(latency < Duration::from_secs(1), "{latency:?}");
    assert_eq!(next.tail, "done\n", "{next:?}");
}

#[test]
fn background_list_ends_with_its_command() {
    let (_temporary, workspace) = create_workspace();

    let result = execute(
        &workspace,
        build_request("while true; do sleep 1; done & echo done"),
    )
    .expect("command should run");

    assert_eq!(result.tail, "done\n");
    assert!(!result.output_open);
}

#[test]
fn blocked_job_times_out_and_closes() {
    let (_temporary, workspace) = create_workspace();
    let registry = CommandJobRegistry::new(workspace, CommandJobLimits::default());
    let started = Instant::now();
    let slow = start_job(&registry, BLOCKED, Some(Duration::from_secs(1)));
    start_job(&registry, BLOCKED, None);

    let ended = registry
        .wait(
            slow,
            0,
            false,
            Duration::from_secs(10),
            &CommandCancellation::new(),
        )
        .expect("job should end");
    registry.close();

    assert_eq!(ended.status, CommandJobStatus::TimedOut);
    assert_eq!(ended.head, "before\n");
    assert!(
        started.elapsed() < Duration::from_secs(3),
        "{:?}",
        started.elapsed()
    );
}

#[test]
fn kill_ends_a_write_that_the_job_does_not_read() {
    let (_temporary, workspace) = create_workspace();
    let registry = CommandJobRegistry::new(workspace, CommandJobLimits::default());
    let job = start_job(&registry, BLOCKED, None);

    thread::scope(|scope| {
        let write = scope.spawn(|| registry.write(job, &[b'x'; 1 << 20]));
        thread::sleep(Duration::from_millis(200));
        assert!(!write.is_finished());

        let killed = Instant::now();
        registry
            .signal(job, CommandJobSignal::Kill)
            .expect("job should stop");
        let written = write.join().expect("write should join");

        assert!(killed.elapsed() < Duration::from_secs(1));
        assert!(
            matches!(written, Err(CommandError::Execution(_))),
            "{written:?}"
        );
    });
}

fn create_workspace() -> (TempDir, Workspace) {
    let temporary = TempDir::new().expect("temporary directory should exist");
    let workspace = Workspace::new(
        temporary.path().to_str().expect("path should be UTF-8"),
        None,
    )
    .expect("workspace should exist");
    (temporary, workspace)
}

fn start_job(registry: &CommandJobRegistry, command: &str, timeout: Option<Duration>) -> u64 {
    registry
        .start(CommandJobRequest {
            command: command.to_owned(),
            cwd: None,
            env: Vec::new(),
            env_remove: Vec::new(),
            timeout,
            terminal: None,
            max_buffer_bytes: 1_048_576,
            owner_tag: None,
        })
        .expect("job should start")
        .job_id
}
