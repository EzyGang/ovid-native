use std::fs;

use ovid_native_core::{Cancellation, WorkControl, sha256};
use tempfile::tempdir;

use crate::documents::test_fixtures::{LIMITS, control, pdf, state};
use crate::documents::{
    DocumentError, DocumentFormat, DocumentLimits, EncodingSource, decode_text, inspect, read_bytes,
};

#[test]
fn inspect_reports_size_digest_type_and_encoding() {
    let root = tempdir().expect("root");
    fs::write(root.path().join("notes.txt"), b"plain text\n").expect("text");
    fs::write(root.path().join("report.pdf"), pdf(&["One"])).expect("pdf");
    fs::write(root.path().join("pixel.png"), b"\x89PNG\r\n\x1a\n0000").expect("png");
    let documents = state(root.path(), LIMITS);

    let text = inspect(&documents, "notes.txt", 0, &control()).expect("text inspection");
    let report = inspect(&documents, "report.pdf", 0, &control()).expect("pdf inspection");
    let pixel = inspect(&documents, "pixel.png", 1024, &control()).expect("png inspection");

    assert_eq!(text.size, 11);
    assert_eq!(text.sha256, sha256(b"plain text\n"));
    assert_eq!(text.format, DocumentFormat::Text);
    assert_eq!(text.mime_type, Some("text/plain"));
    assert_eq!(text.encoding, Some(("UTF-8", EncodingSource::Utf8)));
    assert_eq!(text.data, None);
    assert_eq!(report.format, DocumentFormat::Pdf);
    assert_eq!(report.encoding, None);
    assert_eq!(pixel.format, DocumentFormat::Image);
    assert_eq!(pixel.mime_type, Some("image/png"));
    assert_eq!(pixel.data.as_deref(), Some(&b"\x89PNG\r\n\x1a\n0000"[..]));
}

#[test]
fn decode_text_reads_utf16_latin1_and_labelled_text() {
    let root = tempdir().expect("root");
    let utf16 = [
        &[0xff, 0xfe][..],
        &"Grüße\n"
            .encode_utf16()
            .flat_map(u16::to_le_bytes)
            .collect::<Vec<_>>(),
    ]
    .concat();
    fs::write(root.path().join("utf16.txt"), utf16).expect("utf16");
    fs::write(
        root.path().join("latin1.txt"),
        b"caf\xe9 cr\xe8me br\xfbl\xe9e\n",
    )
    .expect("latin1");
    let documents = state(root.path(), LIMITS);

    let wide = decode_text(&documents, "utf16.txt", None, &control()).expect("utf16 decode");
    let latin = decode_text(&documents, "latin1.txt", None, &control()).expect("latin1 decode");
    let labelled =
        decode_text(&documents, "latin1.txt", Some("latin1"), &control()).expect("label decode");

    assert_eq!(
        (wide.text.as_str(), wide.encoding, wide.source),
        ("Grüße\n", "UTF-16LE", "bom")
    );
    assert_eq!(
        (latin.text.as_str(), latin.source),
        ("café crème brûlée\n", "detected")
    );
    assert_eq!(
        (labelled.encoding, labelled.source),
        ("windows-1252", "label")
    );
    assert!(!latin.malformed && !latin.truncated);
    assert_eq!(
        decode_text(
            &documents,
            "latin1.txt",
            Some("no-such-encoding"),
            &control()
        ),
        Err(DocumentError::Configuration(
            "unknown encoding label: no-such-encoding".to_owned()
        ))
    );
}

#[test]
fn decode_text_truncates_at_the_character_limit_and_marks_malformed_input() {
    let root = tempdir().expect("root");
    fs::write(root.path().join("long.txt"), "äöü".repeat(10)).expect("long");
    fs::write(root.path().join("broken.txt"), b"ok \xff\xfe").expect("broken");
    let documents = state(
        root.path(),
        DocumentLimits {
            max_text_chars: 4,
            ..LIMITS
        },
    );

    let long = decode_text(&documents, "long.txt", None, &control()).expect("long decode");
    let broken = decode_text(&documents, "broken.txt", Some("utf-8"), &control()).expect("broken");

    assert_eq!((long.text.as_str(), long.truncated), ("äöüä", true));
    assert!(broken.malformed);
}

#[test]
fn read_bytes_returns_a_bounded_range() {
    let root = tempdir().expect("root");
    fs::write(root.path().join("data.bin"), b"\x00\x01\x02\x03\x04\x05").expect("data");
    let documents = state(root.path(), LIMITS);

    let range = read_bytes(&documents, "data.bin", 2, 3, &control()).expect("range");
    let tail = read_bytes(&documents, "data.bin", 10, 3, &control()).expect("tail");

    assert_eq!(
        (range.offset, range.data, range.total_bytes),
        (2, vec![2, 3, 4], 6)
    );
    assert_eq!((tail.offset, tail.data), (6, Vec::new()));
}

#[test]
fn operations_reject_paths_outside_the_root_and_large_inputs() {
    let root = tempdir().expect("root");
    let outside = tempdir().expect("outside");
    fs::write(outside.path().join("secret.txt"), b"secret").expect("secret");
    fs::write(root.path().join("large.txt"), b"0123456789").expect("large");
    let documents = state(
        root.path(),
        DocumentLimits {
            max_input_bytes: 4,
            ..LIMITS
        },
    );

    let escaped = inspect(&documents, "../secret.txt", 0, &control());
    let large = inspect(&documents, "large.txt", 0, &control());
    let missing = read_bytes(&documents, "missing.txt", 0, 1, &control());

    assert!(matches!(escaped, Err(DocumentError::Path(_))));
    assert!(matches!(missing, Err(DocumentError::Path(_))));
    assert_eq!(
        large,
        Err(DocumentError::Limit(
            "large.txt is larger than the max_input_bytes limit of 4 bytes".to_owned()
        ))
    );
}

#[test]
fn operations_stop_at_cancellation_and_after_close() {
    let root = tempdir().expect("root");
    fs::write(root.path().join("notes.txt"), b"text").expect("text");
    let documents = state(root.path(), LIMITS);
    let cancellation = Cancellation::new();
    cancellation.cancel();
    let cancelled = WorkControl::new(cancellation, None);

    let stopped = decode_text(&documents, "notes.txt", None, &cancelled);
    documents.workspace.close();
    let closed = inspect(&documents, "notes.txt", 0, &control());

    assert_eq!(stopped, Err(DocumentError::Cancelled));
    assert_eq!(closed, Err(DocumentError::Closed));
}
