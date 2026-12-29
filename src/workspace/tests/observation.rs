use crate::workspace::tests::create_workspace;
use crate::workspace::{WorkspaceError, line_hash::compute_short_line_hash, observe_source_lines};

#[test]
fn short_line_hash_matches_xxh32_reference_low_bytes() {
    assert_eq!(compute_short_line_hash(b""), 0x05);
    assert_eq!(compute_short_line_hash(b"a"), 0x56);
    assert_eq!(compute_short_line_hash(b"hello"), 0xf9);
}

#[test]
fn source_evidence_validates_utf8_spans_and_complete_line_claims() {
    let (_root, workspace) = create_workspace(&[
        ("source.txt", "one\nβeta\n"),
        ("crlf.txt", "one\r\nbeta\r\n"),
    ]);
    let claims = [(1, "one".to_owned()), (2, "βeta".to_owned())];
    let crlf_claims = [(2, "beta".to_owned())];

    for (path, claims, span, is_complete, is_valid) in [
        ("source.txt", &claims[..], (1, 0, 2, 9), true, true),
        // The span can include the final line ending.
        ("source.txt", &claims[1..], (2, 4, 2, 10), false, true),
        ("crlf.txt", &crlf_claims[..], (2, 5, 2, 11), false, true),
        // Byte 5 is inside of a character.
        ("source.txt", &claims[..], (2, 4, 2, 5), true, false),
        // The claims do not have line 2.
        ("source.txt", &claims[..1], (1, 0, 2, 9), false, false),
    ] {
        let observed = observe_source_lines(&workspace, path, claims, &[span], is_complete);
        match observed {
            Ok(_) => assert!(is_valid, "{path} {span:?}"),
            Err(WorkspaceError::ObservationNotFound(_)) => assert!(!is_valid, "{path} {span:?}"),
            Err(error) => panic!("{path} {span:?}: {error:?}"),
        }
    }
}
