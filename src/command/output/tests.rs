use std::fs;
use std::io::{self, PipeReader, Read, Write};
use std::sync::{Arc, mpsc};
use std::thread;

use tempfile::TempDir;

use crate::command::CommandError;
use crate::command::output::{CapturedOutput, OutputArtifact, OutputCapture};

struct FailingReader;

impl Read for FailingReader {
    fn read(&mut self, _buffer: &mut [u8]) -> io::Result<usize> {
        Err(io::Error::other("pipe failed"))
    }
}

struct ChunkedReader<'a> {
    bytes: &'a [u8],
    size: usize,
}

impl Read for ChunkedReader<'_> {
    fn read(&mut self, buffer: &mut [u8]) -> io::Result<usize> {
        let length = self.size.min(buffer.len()).min(self.bytes.len());
        let (chunk, rest) = self.bytes.split_at(length);
        buffer[..length].copy_from_slice(chunk);
        self.bytes = rest;
        Ok(length)
    }
}

struct SignallingReader {
    first: Option<&'static [u8]>,
    pushed: mpsc::Sender<()>,
    rest: PipeReader,
}

impl Read for SignallingReader {
    fn read(&mut self, buffer: &mut [u8]) -> io::Result<usize> {
        if let Some(first) = self.first.take() {
            buffer[..first.len()].copy_from_slice(first);
            return Ok(first.len());
        }
        let _ = self.pushed.send(());
        self.rest.read(buffer)
    }
}

#[test]
fn capture_keeps_head_and_tail_of_large_output() {
    let printed = build_printed(200 * 1024);

    let output = capture(printed.as_slice(), 16_384, 65_536, None).expect("capture should succeed");

    assert_eq!(output.head.as_bytes(), &printed[..16_384]);
    assert_eq!(output.tail.as_bytes(), &printed[printed.len() - 49_152..]);
    assert_eq!(output.omitted_bytes, 200 * 1024 - 65_536);
    assert_eq!(
        (output.artifact_bytes, output.artifact_dropped_bytes),
        (0, 0)
    );
}

#[test]
fn capture_without_head_keeps_the_tail_only() {
    let output = capture(&b"1234567890123"[..], 0, 10, None).expect("capture should succeed");

    assert_eq!(output, build_captured_output("", "4567890123", 3));
}

#[test]
fn capture_with_head_budget_only_keeps_the_head() {
    let output = capture(&b"1234567890123"[..], 10, 10, None).expect("capture should succeed");

    assert_eq!(output, build_captured_output("1234567890", "", 3));
}

#[test]
fn capture_returns_small_output_without_duplicates() {
    assert_eq!(
        capture(&b"abcdef"[..], 4, 10, None).expect("capture should succeed"),
        build_captured_output("abcd", "ef", 0)
    );
    assert_eq!(
        capture(&b"ab"[..], 4, 10, None).expect("capture should succeed"),
        build_captured_output("ab", "", 0)
    );
}

#[test]
fn capture_never_splits_multibyte_characters_at_either_cut() {
    for character in ['é', '€', '😀'] {
        let width = character.len_utf8();
        let printed = format!("a{character}xxxxxxxx{character}b");

        let cut = capture(printed.as_bytes(), 2, 4, None).expect("capture should succeed");
        let whole_head = capture(printed.as_bytes(), 1 + width, 3 + width, None)
            .expect("capture should succeed");
        let fits = capture(format!("a{character}").as_bytes(), 2, 10, None)
            .expect("capture should succeed");

        let omitted = u64::try_from(printed.len() - 2).expect("length should fit");
        assert_eq!(cut, build_captured_output("a", "b", omitted));
        let omitted = u64::try_from(printed.len() - 2 - width).expect("length should fit");
        assert_eq!(
            whole_head,
            build_captured_output(&format!("a{character}"), "b", omitted)
        );
        assert_eq!(fits, build_captured_output("a", &character.to_string(), 0));
    }
}

#[test]
fn capture_decodes_invalid_printed_bytes_lossily() {
    assert_eq!(
        capture(&[b'a', 0xFF, b'b'][..], 3, 3, None).expect("capture should succeed"),
        build_captured_output("a\u{FFFD}b", "", 0)
    );
    assert_eq!(
        capture(&[0x80; 6][..], 6, 6, None).expect("capture should succeed"),
        build_captured_output(&"\u{FFFD}".repeat(6), "", 0)
    );
}

#[test]
fn capture_reports_read_failures() {
    let result = capture(FailingReader, 0, 10, None);

    assert!(
        matches!(&result, Err(CommandError::Output(message)) if message == "pipe failed"),
        "{result:?}"
    );
}

#[test]
fn capture_writes_no_artifact_file_for_output_within_the_limit() {
    let temporary = TempDir::new().expect("temporary directory should exist");
    let path = temporary.path().join("output.txt");

    let output = capture(&b"abcdef"[..], 4, 6, Some(build_artifact(&path, 64)))
        .expect("capture should succeed");

    assert_eq!(output, build_captured_output("abcd", "ef", 0));
    assert!(!path.exists());
}

#[test]
fn capture_writes_the_full_output_and_keeps_head_and_tail_unchanged() {
    let temporary = TempDir::new().expect("temporary directory should exist");
    let path = temporary.path().join("output.txt");
    let printed = build_printed(200 * 1024);
    let reader = ChunkedReader {
        bytes: &printed,
        size: 1_000,
    };

    let output = capture(reader, 16_384, 65_536, Some(build_artifact(&path, 1 << 20)))
        .expect("capture should succeed");
    let preview =
        capture(printed.as_slice(), 16_384, 65_536, None).expect("capture should succeed");

    assert_eq!(fs::read(&path).expect("artifact should exist"), printed);
    assert_eq!(
        (output.head, output.tail, output.omitted_bytes),
        (preview.head, preview.tail, preview.omitted_bytes)
    );
    assert_eq!(output.artifact_bytes, 200 * 1024);
    assert_eq!(output.artifact_dropped_bytes, 0);
}

#[test]
fn capture_stops_the_artifact_at_its_limit_and_counts_the_rest() {
    let temporary = TempDir::new().expect("temporary directory should exist");
    let printed = build_printed(200 * 1024);
    let streamed = temporary.path().join("streamed.txt");
    let buffered = temporary.path().join("buffered.txt");

    let output = capture(
        printed.as_slice(),
        16_384,
        65_536,
        Some(build_artifact(&streamed, 100_000)),
    )
    .expect("capture should succeed");
    let small = capture(
        &b"1234567890123"[..],
        4,
        10,
        Some(build_artifact(&buffered, 5)),
    )
    .expect("capture should succeed");

    assert_eq!(
        fs::read(&streamed).expect("artifact should exist"),
        &printed[..100_000]
    );
    assert_eq!(output.artifact_bytes, 100_000);
    assert_eq!(output.artifact_dropped_bytes, 200 * 1024 - 100_000);
    assert_eq!(output.head.as_bytes(), &printed[..16_384]);
    assert_eq!(
        fs::read(&buffered).expect("artifact should exist"),
        b"12345"
    );
    assert_eq!((small.artifact_bytes, small.artifact_dropped_bytes), (5, 8));
}

#[test]
fn capture_keeps_the_result_and_reports_artifact_failures_without_the_path() {
    let temporary = TempDir::new().expect("temporary directory should exist");
    let missing = temporary.path().join("missing").join("output.txt");
    let existing = temporary.path().join("existing.txt");
    fs::write(&existing, "kept").expect("existing file should be written");

    let outputs = [&missing, &existing].map(|path| {
        capture(&b"1234567890123"[..], 0, 10, Some(build_artifact(path, 64)))
            .expect("capture should succeed")
    });

    for output in outputs {
        let error = output
            .artifact_error
            .clone()
            .expect("the write should fail");
        assert!(error.starts_with("cannot write the command output file: "));
        assert!(!error.contains(temporary.path().to_string_lossy().as_ref()));
        assert_eq!(
            CapturedOutput {
                artifact_error: None,
                ..output
            },
            build_captured_output("", "4567890123", 3)
        );
    }
    assert_eq!(fs::read_to_string(&existing).expect("file"), "kept");
}

#[cfg(unix)]
#[test]
fn capture_creates_the_artifact_file_for_the_owner_only() {
    use std::os::unix::fs::PermissionsExt;

    let temporary = TempDir::new().expect("temporary directory should exist");
    let path = temporary.path().join("output.txt");

    capture(
        &b"1234567890123"[..],
        0,
        10,
        Some(build_artifact(&path, 64)),
    )
    .expect("capture should succeed");

    let metadata = fs::metadata(&path).expect("artifact should exist");
    assert_eq!(metadata.permissions().mode() & 0o777, 0o600);
}

#[test]
fn take_returns_the_output_so_far_and_the_read_drops_later_bytes() {
    let (rest, mut writer) = io::pipe().expect("pipe should open");
    let (pushed, first_pushed) = mpsc::channel();
    let output = Arc::new(OutputCapture::new(0, 10, None));
    let reading = Arc::clone(&output);
    let reader = thread::spawn(move || {
        reading.read(SignallingReader {
            first: Some(b"before"),
            pushed,
            rest,
        });
    });
    first_pushed
        .recv()
        .expect("the first chunk should be pushed");

    let taken = output.take().expect("take should succeed");
    writer
        .write_all(&[b'x'; 1 << 20])
        .expect("the read should drain later bytes");
    drop(writer);
    reader.join().expect("the read should end");

    assert_eq!(
        taken,
        CapturedOutput {
            open: true,
            ..build_captured_output("", "before", 0)
        }
    );
}

fn capture<R>(
    reader: R,
    head_limit: usize,
    output_limit: usize,
    artifact: Option<OutputArtifact>,
) -> Result<CapturedOutput, CommandError>
where
    R: Read,
{
    let output = OutputCapture::new(head_limit, output_limit, artifact);
    output.read(reader);
    output.take()
}

fn build_printed(length: usize) -> Vec<u8> {
    (0..length).map(|index| b'a' + (index % 26) as u8).collect()
}

fn build_artifact(path: &std::path::Path, max_bytes: u64) -> OutputArtifact {
    OutputArtifact {
        path: path.to_path_buf(),
        max_bytes,
    }
}

fn build_captured_output(head: &str, tail: &str, omitted_bytes: u64) -> CapturedOutput {
    CapturedOutput {
        head: head.to_owned(),
        tail: tail.to_owned(),
        omitted_bytes,
        artifact_bytes: 0,
        artifact_dropped_bytes: 0,
        artifact_error: None,
        open: false,
    }
}
