use std::fs;

use ovid_native_core::{LineRange, RenderedLine, Workspace};

use super::hashline::{apply_hashline_sections, build_put_range};
use crate::workspace::hashline_types::{HashlineOperation, HashlineSection};
use crate::workspace::line_hash::compute_short_line_hash;
use crate::workspace::{WorkspaceError, read_file};

pub(super) fn build_source(lines: usize) -> String {
    (1..=lines)
        .map(|number| format!("line {number}\n"))
        .collect()
}

pub(super) fn compute_hash(text: &str) -> String {
    format!("{:02X}", compute_short_line_hash(text.as_bytes()))
}

fn build_replacement(path: &str, tag: &str, line: usize, hash: &str) -> HashlineSection {
    HashlineSection {
        path: path.to_owned(),
        tag: tag.to_owned(),
        operations: vec![build_put_range(line, hash, line, hash, &["changed"])],
    }
}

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
fn unseen_anchor_shows_nearby_rows_that_authorize_the_next_edit() {
    let root = tempfile::tempdir().expect("workspace");
    let path = root.path().join("source.txt");
    fs::write(&path, build_source(10)).expect("source");
    let workspace = Workspace::new(&root.path().to_string_lossy(), None).expect("workspace");
    let partial = read_file(
        &workspace,
        "source.txt",
        &[LineRange { start: 1, end: 1 }],
        None,
    )
    .expect("partial observation");
    let receipt = partial.observation.expect("receipt");
    let hash = compute_hash("line 6");

    let (message, tag, rows) = reject(
        &workspace,
        build_replacement("source.txt", &receipt.tag, 6, &hash),
    );

    assert_eq!(message, "workspace line was not observed: source.txt:6");
    assert_eq!(
        rows.iter().map(|row| row.number).collect::<Vec<_>>(),
        vec![4, 5, 6, 7, 8]
    );
    assert_eq!(rows[2].text, "line 6");
    assert_eq!(fs::read_to_string(&path).expect("source"), build_source(10));

    apply_hashline_sections(
        &workspace,
        &[build_replacement("source.txt", &tag, 6, &hash)],
    )
    .expect("edit with the rejection tag");
    assert!(
        fs::read_to_string(&path)
            .expect("source")
            .contains("line 5\nchanged\nline 7\n")
    );
}

#[test]
fn changed_anchor_shows_current_text_and_keeps_the_old_tag_rejected() {
    let root = tempfile::tempdir().expect("workspace");
    let path = root.path().join("source.txt");
    fs::write(&path, "one\ntwo\nthree\n").expect("source");
    let workspace = Workspace::new(&root.path().to_string_lossy(), None).expect("workspace");
    let complete = read_file(&workspace, "source.txt", &[], None).expect("observation");
    let receipt = complete.observation.expect("receipt");
    fs::write(&path, "one\nmodified\nthree\n").expect("external change");
    let old_hash = &complete.lines[1].short_hash;

    let (message, tag, rows) = reject(
        &workspace,
        build_replacement("source.txt", &receipt.tag, 2, old_hash),
    );

    assert_eq!(message, "Hashline anchor hash changed; reread source.txt:2");
    assert_ne!(tag, receipt.tag);
    assert_eq!(rows[1].number, 2);
    assert_eq!(rows[1].text, "modified");
    assert!(
        apply_hashline_sections(
            &workspace,
            &[build_replacement(
                "source.txt",
                &receipt.tag,
                2,
                &rows[1].short_hash
            )]
        )
        .is_err()
    );
    assert_eq!(
        fs::read_to_string(&path).expect("source"),
        "one\nmodified\nthree\n"
    );

    apply_hashline_sections(
        &workspace,
        &[build_replacement(
            "source.txt",
            &tag,
            2,
            &rows[1].short_hash,
        )],
    )
    .expect("edit with the rejection tag");
    assert_eq!(
        fs::read_to_string(&path).expect("source"),
        "one\nchanged\nthree\n"
    );
}

#[test]
fn rejection_rows_stop_at_eighty() {
    let root = tempfile::tempdir().expect("workspace");
    fs::write(root.path().join("source.txt"), build_source(200)).expect("source");
    let workspace = Workspace::new(&root.path().to_string_lossy(), None).expect("workspace");
    let partial = read_file(
        &workspace,
        "source.txt",
        &[LineRange { start: 1, end: 1 }],
        None,
    )
    .expect("partial observation");
    let receipt = partial.observation.expect("receipt");
    let operations = (1..=19)
        .map(|index| HashlineOperation {
            kind: "put_before".to_owned(),
            start: Some(index * 10),
            start_hash: Some(compute_hash(&format!("line {}", index * 10))),
            end: None,
            end_hash: None,
            body: vec!["added".to_owned()],
            register: None,
            destination: None,
        })
        .collect();

    let (_, _, rows) = reject(
        &workspace,
        HashlineSection {
            path: "source.txt".to_owned(),
            tag: receipt.tag,
            operations,
        },
    );

    assert_eq!(rows.len(), 80);
    assert_eq!(rows[0].number, 8);
    assert_eq!(rows[79].number, 162);
}

#[test]
fn hashless_anchors_of_an_old_tag_show_each_statement_with_current_hashes() {
    let root = tempfile::tempdir().expect("workspace");
    let path = root.path().join("source.txt");
    fs::write(&path, build_source(10)).expect("source");
    let workspace = Workspace::new(&root.path().to_string_lossy(), None).expect("workspace");
    let observed = read_file(&workspace, "source.txt", &[], None).expect("observation");
    let receipt = observed.observation.expect("receipt");
    let changed = build_source(10).replacen("line 1\n", "first\n", 1);
    fs::write(&path, &changed).expect("external change");
    let base = HashlineOperation {
        kind: "put_before".to_owned(),
        start: Some(8),
        start_hash: None,
        end: None,
        end_hash: None,
        body: Vec::new(),
        register: None,
        destination: None,
    };
    let operations = vec![
        HashlineOperation {
            kind: "cut_range".to_owned(),
            start: Some(2),
            end: Some(3),
            register: Some("kept".to_owned()),
            ..base.clone()
        },
        HashlineOperation {
            end_hash: None,
            ..build_put_range(4, &compute_hash("line 4"), 5, "", &["added"])
        },
        HashlineOperation {
            kind: "put_after_block".to_owned(),
            start: Some(6),
            body: vec!["added".to_owned()],
            ..base.clone()
        },
        base,
    ];

    let (message, tag, rows) = reject(
        &workspace,
        HashlineSection {
            path: "source.txt".to_owned(),
            tag: receipt.tag.clone(),
            operations,
        },
    );

    let hash = |line: usize| compute_hash(&format!("line {line}"));
    assert_eq!(
        message,
        format!(
            "Each anchor needs its line hash, because source.txt#{} does not name the current content \
             of source.txt.\nLines 2 and 3 need their hashes: write CUT 2:{}.=3:{} @kept.\nLine 5 needs \
             its hash: write PUT 4:{}.=5:{}:.\nLine 6 needs its hash: write PUT >6:{}*:.\nLine 8 needs \
             its hash: write PUT <8:{}.",
            receipt.tag,
            hash(2),
            hash(3),
            hash(4),
            hash(5),
            hash(6),
            hash(8)
        )
    );
    assert_ne!(tag, receipt.tag);
    assert_eq!(
        rows.iter().map(|row| row.number).collect::<Vec<_>>(),
        (1..=10).collect::<Vec<_>>()
    );
    assert_eq!(fs::read_to_string(&path).expect("source"), changed);
}
