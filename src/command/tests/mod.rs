use std::fs;
use std::thread;
use std::time::{Duration, Instant};

use ovid_native_core::Workspace;
use tempfile::TempDir;

use super::{CommandCancellation, CommandError, CommandRequest, execute};

mod blocked;
mod cwd;
#[cfg(unix)]
mod detached;
mod parse;
mod recursion;
mod scope;

#[test]
fn command_runs_in_workspace_with_environment_and_merged_output() {
    let temporary = TempDir::new().expect("temporary directory should exist");
    fs::create_dir(temporary.path().join("nested")).expect("nested directory should exist");
    let workspace = Workspace::new(
        temporary.path().to_str().expect("path should be UTF-8"),
        None,
    )
    .expect("workspace should exist");
    let mut request =
        build_request("printf '%s|%s' \"$CUSTOM\" \"$PWD\"; printf '|error' >&2; exit 7");
    request.cwd = Some("nested".to_owned());
    request.env = vec![("CUSTOM".to_owned(), "value".to_owned())];

    let result = execute(&workspace, request).expect("command should run");

    assert_eq!(
        result.tail,
        format!(
            "value|{}|error",
            dunce::simplified(workspace.root()).join("nested").display()
        )
    );
    assert_eq!(result.exit_code, Some(7));
    assert!(!result.timed_out);
    assert!(result.head.is_empty());
    assert_eq!(result.omitted_bytes, 0);
}

#[test]
fn command_uses_embedded_bash_parsing_without_external_programs() {
    let temporary = TempDir::new().expect("temporary directory should exist");
    let workspace = Workspace::new(
        temporary.path().to_str().expect("path should be UTF-8"),
        None,
    )
    .expect("workspace should exist");
    let mut request = build_request(
        "values=(one two); total=$((2 + 3)); \
     for value in \"${values[@]}\"; do printf '%s-' \"$value\"; done; \
     false || printf 'recovered-%s\\n' \"$total\"",
    );
    request.env = vec![("PATH".to_owned(), String::new())];

    let result = execute(&workspace, request).expect("embedded command should run");

    assert_eq!(result.tail, "one-two-recovered-5\n");
    assert_eq!(result.exit_code, Some(0));
}

#[test]
fn command_handles_control_flow_and_redirection_inside_workspace() {
    let temporary = TempDir::new().expect("temporary directory should exist");
    let workspace = Workspace::new(
        temporary.path().to_str().expect("path should be UTF-8"),
        None,
    )
    .expect("workspace should exist");

    let result = execute(
        &workspace,
        build_request("for value in alpha beta; do printf '%s\\n' \"$value\"; done > values.txt"),
    )
    .expect("redirection should run");

    assert_eq!(result.exit_code, Some(0));
    assert_eq!(
        fs::read_to_string(workspace.root().join("values.txt"))
            .expect("redirected file should exist"),
        "alpha\nbeta\n"
    );
}

#[test]
fn command_accepts_contained_absolute_cwd_and_bounds_output() {
    let temporary = TempDir::new().expect("temporary directory should exist");
    let workspace = Workspace::new(
        temporary.path().to_str().expect("path should be UTF-8"),
        None,
    )
    .expect("workspace should exist");
    let mut request = build_request("printf 1234567890123");
    request.cwd = Some(temporary.path().display().to_string());
    request.max_output_bytes = 10;
    let mut headed = request.clone();
    headed.max_head_bytes = 4;

    let result = execute(&workspace, request).expect("command should run");
    let headed = execute(&workspace, headed).expect("command with a head should run");

    assert!(result.head.is_empty());
    assert_eq!(result.tail, "4567890123");
    assert_eq!(result.omitted_bytes, 3);
    assert_eq!(result.exit_code, Some(0));
    assert_eq!(headed.head, "1234");
    assert_eq!(headed.tail, "890123");
    assert_eq!(headed.omitted_bytes, 3);
}

#[test]
#[ignore = "helper process for command cancellation tests"]
fn command_child_sleeps() {
    thread::sleep(Duration::from_secs(30));
}

fn build_sleeping_command() -> String {
    let executable = std::env::current_exe().expect("test executable should have a path");
    let escaped = executable.display().to_string().replace('\'', "'\\''");
    format!("'{escaped}' --exact command::tests::command_child_sleeps --ignored")
}

#[test]
fn command_timeout_kills_the_process_group() {
    let temporary = TempDir::new().expect("temporary directory should exist");
    let workspace = Workspace::new(
        temporary.path().to_str().expect("path should be UTF-8"),
        None,
    )
    .expect("workspace should exist");
    let mut request = build_request(&build_sleeping_command());
    request.timeout = Duration::from_secs(1);
    let started = Instant::now();

    let result = execute(&workspace, request).expect("timeout should return a result");

    assert!(result.timed_out, "{result:?}");
    assert_eq!(result.exit_code, None);
    assert!(started.elapsed() < Duration::from_secs(4));
}

#[test]
fn command_cancellation_stops_the_process_scope_within_50_ms() {
    let temporary = TempDir::new().expect("temporary directory should exist");
    let workspace = Workspace::new(
        temporary.path().to_str().expect("path should be UTF-8"),
        None,
    )
    .expect("workspace should exist");
    let request = build_request(&build_sleeping_command());
    let cancellation = request.cancellation.clone();
    let worker = thread::spawn(move || execute(&workspace, request));
    thread::sleep(Duration::from_millis(500));

    let cancelled = Instant::now();
    cancellation.cancel();
    let result = worker.join().expect("command worker should join");
    let latency = cancelled.elapsed();

    assert!(matches!(result, Err(CommandError::Cancelled)), "{result:?}");
    assert!(latency <= Duration::from_millis(50), "{latency:?}");
}

#[test]
fn every_command_run_marks_the_workspace_changed() {
    let temporary = TempDir::new().expect("temporary directory should exist");
    let workspace = Workspace::new(
        temporary.path().to_str().expect("path should be UTF-8"),
        None,
    )
    .expect("workspace should exist");
    let initial = workspace.revision();
    let cancelled = build_request(&build_sleeping_command());
    cancelled.cancellation.cancel();

    let failed = execute(&workspace, build_request("echo hi > new.txt; exit 3"))
        .expect("failing command should run");
    let result = execute(&workspace, cancelled);

    assert_eq!(failed.exit_code, Some(3));
    assert_eq!(failed.workspace_revision, initial + 1);
    assert!(temporary.path().join("new.txt").is_file());
    assert!(matches!(result, Err(CommandError::Cancelled)), "{result:?}");
    assert_eq!(workspace.revision(), initial + 2);
}

#[test]
fn command_rejects_invalid_configuration_and_paths() {
    let temporary = TempDir::new().expect("temporary directory should exist");
    let workspace = Workspace::new(
        temporary.path().to_str().expect("path should be UTF-8"),
        None,
    )
    .expect("workspace should exist");
    fs::write(temporary.path().join("file.txt"), "file").expect("file should exist");

    let mut invalid_timeout = build_request("true");
    invalid_timeout.timeout = Duration::ZERO;
    assert!(matches!(
        execute(&workspace, invalid_timeout),
        Err(CommandError::Configuration(_))
    ));

    let mut invalid_environment = build_request("true");
    invalid_environment.env = vec![("BAD=NAME".to_owned(), "value".to_owned())];
    assert!(matches!(
        execute(&workspace, invalid_environment),
        Err(CommandError::Configuration(_))
    ));

    let mut oversized_head = build_request("true");
    oversized_head.max_head_bytes = oversized_head.max_output_bytes + 1;
    assert!(matches!(
        execute(&workspace, oversized_head),
        Err(CommandError::Configuration(_))
    ));

    let mut not_directory = build_request("true");
    not_directory.cwd = Some("file.txt".to_owned());
    assert!(matches!(
        execute(&workspace, not_directory),
        Err(CommandError::Path(message)) if message.contains("not a directory")
    ));
    assert_eq!(workspace.revision(), 1);

    workspace.close();
    assert!(matches!(
        execute(&workspace, build_request("true")),
        Err(CommandError::Closed)
    ));
}

fn build_request(command: &str) -> CommandRequest {
    CommandRequest {
        command: command.to_owned(),
        cwd: None,
        env: Vec::new(),
        env_remove: Vec::new(),
        timeout: Duration::from_secs(300),
        max_output_bytes: 65_536,
        max_head_bytes: 0,
        cancellation: CommandCancellation::new(),
        owner_tag: None,
        artifact: None,
    }
}
