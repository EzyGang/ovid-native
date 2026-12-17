use std::sync::Arc;
use std::time::Duration;

use ovid_native_core::Workspace;
use ovid_native_process::TerminalSize;
use tempfile::TempDir;

use crate::command::jobs::ring::{BufferBudget, OutputRing, RingRead, strip_ansi};
use crate::command::jobs::types::JOB_HEAD_BYTES;
use crate::command::jobs::{
    CommandJobLimits, CommandJobRegistry, CommandJobRequest, CommandJobSignal, CommandJobStatus,
};
use crate::command::{CommandCancellation, CommandError};

#[test]
fn job_end_marks_the_workspace_changed() {
    let temporary = TempDir::new().expect("temporary directory should exist");
    let workspace = Workspace::new(
        temporary.path().to_str().expect("path should be UTF-8"),
        None,
    )
    .expect("workspace should exist");
    let initial = workspace.revision();
    let registry = CommandJobRegistry::new(workspace.clone(), CommandJobLimits::default());
    let job = CommandJobRequest {
        command: "echo hi > new.txt".to_owned(),
        ..build_request()
    };
    let started = registry.start(job).expect("job should start");

    let ended = registry
        .wait(
            started.job_id,
            0,
            false,
            Duration::from_secs(10),
            &CommandCancellation::new(),
        )
        .expect("job should end");

    assert_eq!(ended.status, CommandJobStatus::Exited);
    assert_eq!(workspace.revision(), initial + 1);
    assert!(temporary.path().join("new.txt").is_file());
}

#[test]
fn ring_returns_only_bytes_after_the_offset() {
    let mut ring = create_ring(4, 16, 1_024);
    ring.push(b"abcdef");
    let first = ring.read(0, true);
    ring.push(b"gh");

    let second = ring.read(first.next_offset, true);

    assert_eq!(first, build_ring_read("abcd", "ef", 0, 6, 0));
    assert_eq!(second, build_ring_read("", "gh", 0, 8, 0));
    assert_eq!(ring.read(99, true), build_ring_read("", "", 0, 8, 0));
}

#[test]
fn ring_keeps_the_head_and_drops_the_oldest_tail_bytes_on_overflow() {
    let mut ring = create_ring(4, 10, 1_024);
    ring.push(b"0123456789");
    ring.push(b"abcdef");

    assert_eq!(
        ring.read(0, true),
        build_ring_read("0123", "abcdef", 6, 16, 6)
    );
    assert_eq!(
        ring.read(2, true),
        build_ring_read("23", "abcdef", 6, 16, 6)
    );
    assert_eq!(ring.read(12, true), build_ring_read("", "cdef", 0, 16, 6));
}

#[test]
fn ring_never_splits_characters_at_its_cuts() {
    for character in ['é', '€', '😀'] {
        let printed = format!("a{character}xxxx{character}b");
        let mut ring = create_ring(2, 4, 1_024);
        ring.push(printed.as_bytes());

        let cut = ring.read(0, true);
        let tail = String::from_utf8(cut.tail.clone()).expect("tail should hold whole characters");

        assert_eq!(cut.head, b"a", "{character}");
        assert!(
            printed.ends_with(&tail) && tail.ends_with('b'),
            "{character}"
        );
        assert_eq!(cut.next_offset, printed.len() as u64);
        assert_eq!(
            cut.omitted_bytes + (cut.head.len() + cut.tail.len()) as u64,
            printed.len() as u64
        );
    }
}

#[test]
fn ring_holds_back_a_trailing_partial_character_until_output_completes() {
    let mut ring = create_ring(0, 16, 1_024);
    let euro = "€".as_bytes();
    ring.push(&[b'a', euro[0], euro[1]]);

    let partial = ring.read(0, false);
    ring.push(&euro[2..]);

    assert_eq!(partial, build_ring_read("", "a", 0, 1, 0));
    assert_eq!(
        ring.read(partial.next_offset, false),
        build_ring_read("", "€", 0, 4, 0)
    );
}

#[test]
fn shared_budget_trims_tails_but_never_heads() {
    let budget = Arc::new(BufferBudget::new(16));
    let mut first = OutputRing::new(4, 16, Arc::clone(&budget));
    let mut second = OutputRing::new(4, 16, Arc::clone(&budget));
    let mut third = OutputRing::new(4, 16, Arc::clone(&budget));
    first.push(b"0123456789");
    second.push(b"abcdefghij");
    third.push(b"wxyz12");

    assert_eq!(
        first.read(0, true),
        build_ring_read("0123", "456789", 0, 10, 0)
    );
    assert_eq!(
        second.read(0, true),
        build_ring_read("abcd", "ij", 4, 10, 4)
    );
    assert_eq!(third.read(0, true), build_ring_read("wxyz", "", 2, 6, 2));

    drop(first);
    second.push(b"k");
    assert_eq!(second.read(0, true).tail, "ijk".as_bytes());
}

#[test]
fn strip_ansi_removes_escape_sequences_only() {
    let text = "\u{1b}[1;31mred\u{1b}[0m \u{1b}]0;title\u{7}plain\u{1b}]8;;x\u{1b}\\ end\u{1b}=";

    assert_eq!(strip_ansi(text), "red plain end");
}

#[test]
fn job_request_validation_rejects_invalid_values() {
    let limits = CommandJobLimits::default();
    let valid = build_request();
    let cases = [
        CommandJobRequest {
            command: "a\0".to_owned(),
            ..build_request()
        },
        CommandJobRequest {
            timeout: Some(Duration::ZERO),
            ..build_request()
        },
        CommandJobRequest {
            max_buffer_bytes: JOB_HEAD_BYTES - 1,
            ..build_request()
        },
        CommandJobRequest {
            max_buffer_bytes: limits.buffer_limit + 1,
            ..build_request()
        },
        CommandJobRequest {
            terminal: Some(TerminalSize { cols: 0, rows: 5 }),
            ..build_request()
        },
        CommandJobRequest {
            env_remove: vec!["BAD=NAME".to_owned()],
            ..build_request()
        },
    ];

    assert!(valid.validate(&limits).is_ok());
    for case in cases {
        assert!(matches!(
            case.validate(&limits),
            Err(CommandError::Configuration(_))
        ));
    }
}

#[test]
fn job_signal_parses_known_names() {
    assert_eq!(
        CommandJobSignal::parse("interrupt").ok(),
        Some(CommandJobSignal::Interrupt)
    );
    assert_eq!(
        CommandJobSignal::parse("terminate").ok(),
        Some(CommandJobSignal::Terminate)
    );
    assert_eq!(
        CommandJobSignal::parse("kill").ok(),
        Some(CommandJobSignal::Kill)
    );
    assert!(matches!(
        CommandJobSignal::parse("hup"),
        Err(CommandError::Configuration(_))
    ));
}

fn create_ring(head_limit: usize, capacity: usize, budget: usize) -> OutputRing {
    OutputRing::new(head_limit, capacity, Arc::new(BufferBudget::new(budget)))
}

fn build_ring_read(
    head: &str,
    tail: &str,
    omitted_bytes: u64,
    next_offset: u64,
    truncated_before: u64,
) -> RingRead {
    RingRead {
        head: head.as_bytes().to_vec(),
        tail: tail.as_bytes().to_vec(),
        omitted_bytes,
        next_offset,
        truncated_before,
    }
}

fn build_request() -> CommandJobRequest {
    CommandJobRequest {
        command: "true".to_owned(),
        cwd: None,
        env: Vec::new(),
        env_remove: Vec::new(),
        timeout: None,
        terminal: None,
        max_buffer_bytes: 1_048_576,
        owner_tag: None,
    }
}
