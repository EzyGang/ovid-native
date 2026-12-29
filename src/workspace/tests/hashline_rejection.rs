use std::fs;

use ovid_native_core::{LineRange, RenderedLine, Workspace};

use crate::workspace::hashline_types::{HashlineOperation, HashlineSection};
use crate::workspace::line_hash::format_line_hash;
use crate::workspace::tests::hashline::{apply_hashline_sections, build_range};
use crate::workspace::tests::{build_source, create_workspace, read_text};
use crate::workspace::{WorkspaceError, read_file};

pub(super) fn reject(
    workspace: &Workspace,
    section: HashlineSection,
) -> (String, String, Vec<RenderedLine>) {
    match apply_hashline_sections(workspace, &[section]) {
        Err(WorkspaceError::HashlineRejected {
            message, tag, rows, ..
        }) => (message, tag, rows),
        other => panic!("expected a Hashline rejection, got {other:?}"),
    }
}

#[test]
fn rejection_rows_stop_at_eighty() {
    let (_root, workspace) = create_workspace(&[("source.txt", &build_source(200))]);
    let first_line = LineRange { start: 1, end: 1 };
    let partial = read_file(&workspace, "source.txt", &[first_line], None).expect("observation");
    let operations = (1..=19)
        .map(|index| HashlineOperation {
            kind: "put_before".to_owned(),
            start: Some(index * 10),
            start_hash: Some(format_line_hash(&format!("line {}", index * 10))),
            body: vec!["added".to_owned()],
            ..HashlineOperation::default()
        })
        .collect();

    let (_, _, rows) = reject(
        &workspace,
        HashlineSection {
            path: "source.txt".to_owned(),
            tag: partial.observation.expect("receipt").tag,
            operations,
        },
    );

    assert_eq!(rows.len(), 80);
    assert_eq!(rows[0].number, 8);
    assert_eq!(rows[79].number, 162);
}

#[test]
fn hashless_anchors_of_an_old_tag_show_each_statement_with_current_hashes() {
    let (root, workspace) = create_workspace(&[("source.txt", &build_source(10))]);
    let observed = read_file(&workspace, "source.txt", &[], None).expect("observation");
    let old_tag = observed.observation.expect("receipt").tag;
    let changed = build_source(10).replacen("line 1\n", "first\n", 1);
    fs::write(root.path().join("source.txt"), &changed).expect("external change");
    let hash = |line: usize| format_line_hash(&format!("line {line}"));
    let operations = vec![
        HashlineOperation {
            kind: "cut_range".to_owned(),
            start: Some(2),
            end: Some(3),
            register: Some("kept".to_owned()),
            ..HashlineOperation::default()
        },
        HashlineOperation {
            end_hash: None,
            ..build_range("put_range", (4, &hash(4)), (5, ""), &["added"])
        },
        HashlineOperation {
            kind: "put_after_block".to_owned(),
            start: Some(6),
            body: vec!["added".to_owned()],
            ..HashlineOperation::default()
        },
        HashlineOperation {
            kind: "put_before".to_owned(),
            start: Some(8),
            ..HashlineOperation::default()
        },
    ];

    let (message, tag, rows) = reject(
        &workspace,
        HashlineSection {
            path: "source.txt".to_owned(),
            tag: old_tag.clone(),
            operations,
        },
    );

    assert_eq!(
        message,
        format!(
            "Each anchor needs its line hash, because source.txt#{old_tag} does not name the current \
             content of source.txt.\nLines 2 and 3 need their hashes: write CUT 2:{}.=3:{} @kept.\n\
             Line 5 needs its hash: write PUT 4:{}.=5:{}:.\nLine 6 needs its hash: write PUT >6:{}*:.\n\
             Line 8 needs its hash: write PUT <8:{}.",
            hash(2),
            hash(3),
            hash(4),
            hash(5),
            hash(6),
            hash(8)
        )
    );
    assert_ne!(tag, old_tag);
    assert!(rows.iter().map(|row| row.number).eq(1..=10));
    assert_eq!(read_text(&root, "source.txt"), changed);
}
