use std::fs;

use ovid_native_core::{Workspace, compute_sha256};

use crate::files::FilesState;
use crate::files::hashline::types::{HashlineOperation, HashlineSection};
use crate::workspace::tests::{create_workspace, read_text};
use crate::workspace::{
    EditResult, WorkspaceError, ensure_current_file, read_file, read_file_identity,
};

pub(super) fn apply_hashline_sections(
    workspace: &Workspace,
    sections: &[HashlineSection],
) -> Result<EditResult, WorkspaceError> {
    let files = FilesState::new(workspace.clone());
    let context = files.capture_mutation(Some("hashline".to_owned()))?;
    files.apply_hashline(sections, &context)
}

/// Builds a statement for the lines `start` to `end`, each with its line hash.
pub(super) fn build_range(
    kind: &str,
    (start, start_hash): (usize, &str),
    (end, end_hash): (usize, &str),
    body: &[&str],
) -> HashlineOperation {
    HashlineOperation {
        kind: kind.to_owned(),
        start: Some(start),
        start_hash: Some(start_hash.to_owned()),
        end: Some(end),
        end_hash: Some(end_hash.to_owned()),
        body: body.iter().map(|line| (*line).to_owned()).collect(),
        ..HashlineOperation::default()
    }
}

/// Reads the complete file and builds its section with one statement for `line`.
fn build_section(
    workspace: &Workspace,
    path: &str,
    kind: &str,
    line: usize,
    body: &[&str],
) -> HashlineSection {
    let read = read_file(workspace, path, &[], None).expect("observation");
    let anchor = (line, read.lines[line - 1].short_hash.as_str());
    HashlineSection {
        path: path.to_owned(),
        tag: read.observation.expect("receipt").tag,
        operations: vec![build_range(kind, anchor, anchor, body)],
    }
}

#[test]
fn hashline_replaces_exact_observed_lines_and_returns_fresh_source() {
    let (root, workspace) = create_workspace(&[("source.txt", "one\ntwo\nthree\n")]);
    let section = build_section(&workspace, "source.txt", "put_range", 2, &["changed"]);
    let old_tag = section.tag.clone();

    let result = apply_hashline_sections(&workspace, &[section]).expect("hashline");

    assert_eq!(read_text(&root, "source.txt"), "one\nchanged\nthree\n");
    assert_eq!(result.changes[0].operation, "update");
    let post = &result.post_edit_sources[0];
    assert_eq!(post.lines[0].number, 2);
    assert_eq!(post.lines[0].text, "changed");
    assert_ne!(post.observation.tag, old_tag);
}

#[test]
fn hashline_insertion_beside_a_removed_range_keeps_its_lines_and_inside_it_fails() {
    let removed = ("put_range", 2, 3, "new");
    for (statements, expected) in [
        (
            [removed, ("put_before", 2, 2, "in")],
            Some("one\nin\nnew\nfour\n"),
        ),
        (
            [("put_after", 1, 1, "in"), removed],
            Some("one\nin\nnew\nfour\n"),
        ),
        (
            [removed, ("put_after", 3, 3, "in")],
            Some("one\nnew\nin\nfour\n"),
        ),
        (
            [("cut_range", 2, 3, ""), ("put_before", 2, 2, "in")],
            Some("one\nin\nfour\n"),
        ),
        ([removed, ("put_after", 2, 2, "in")], None),
        ([("put_before", 3, 3, "in"), removed], None),
    ] {
        let (root, workspace) = create_workspace(&[("source.txt", "one\ntwo\nthree\nfour\n")]);
        let read = read_file(&workspace, "source.txt", &[], None).expect("observation");
        let get_anchor = |line: usize| (line, read.lines[line - 1].short_hash.as_str());
        let operations = statements.map(|(kind, start, end, body)| {
            let body: &[&str] = if body.is_empty() { &[] } else { &[body] };
            build_range(kind, get_anchor(start), get_anchor(end), body)
        });
        let section = HashlineSection {
            path: "source.txt".to_owned(),
            tag: read.observation.expect("receipt").tag,
            operations: operations.into(),
        };

        let result = apply_hashline_sections(&workspace, &[section]);

        assert_eq!(result.is_ok(), expected.is_some(), "{statements:?}");
        let kept = expected.unwrap_or("one\ntwo\nthree\nfour\n");
        assert_eq!(read_text(&root, "source.txt"), kept, "{statements:?}");
    }
}

#[test]
fn hashline_resolves_cross_file_registers_in_authored_order() {
    let (root, workspace) =
        create_workspace(&[("source.txt", "a\nmove me"), ("target.txt", "target\n")]);
    let mut cut = build_section(&workspace, "source.txt", "cut_range", 2, &[]);
    let mut paste = build_section(&workspace, "target.txt", "put_end", 1, &[]);
    cut.operations[0].register = Some("moved".to_owned());
    paste.operations[0].register = Some("moved".to_owned());

    apply_hashline_sections(&workspace, &[cut, paste]).expect("hashline");

    assert_eq!(read_text(&root, "source.txt"), "a\n");
    assert_eq!(read_text(&root, "target.txt"), "target\nmove me");
}

#[test]
fn hashline_rejects_path_conflicts_before_committing() {
    let (root, workspace) =
        create_workspace(&[("source.txt", "source\n"), ("target.txt", "target\n")]);
    let source = build_section(&workspace, "source.txt", "put_range", 1, &["changed"]);
    let target = build_section(&workspace, "target.txt", "put_range", 1, &["changed"]);
    let alias = HashlineSection {
        path: "./source.txt".to_owned(),
        ..source.clone()
    };
    let moved = HashlineSection {
        operations: vec![HashlineOperation {
            kind: "move".to_owned(),
            destination: Some("./target.txt".to_owned()),
            ..HashlineOperation::default()
        }],
        ..alias.clone()
    };

    for (sections, reason) in [
        ([source, alias], "duplicate"),
        ([moved, target], "conflicting"),
    ] {
        let error = apply_hashline_sections(&workspace, &sections).expect_err("path conflict");

        assert!(matches!(error, WorkspaceError::Patch(message) if message.contains(reason)));
        assert_eq!(read_text(&root, "source.txt"), "source\n");
        assert_eq!(read_text(&root, "target.txt"), "target\n");
    }
}

#[test]
fn hashline_body_that_makes_a_file_binary_changes_no_file() {
    let (root, workspace) = create_workspace(&[("first.txt", "one\n"), ("second.txt", "two\n")]);
    let sections = [
        build_section(&workspace, "first.txt", "put_range", 1, &["changed"]),
        build_section(&workspace, "second.txt", "put_range", 1, &["a\0b"]),
    ];

    let error = apply_hashline_sections(&workspace, &sections).expect_err("binary content");

    assert!(matches!(error, WorkspaceError::Binary(_)));
    assert_eq!(read_text(&root, "first.txt"), "one\n");
    assert_eq!(read_text(&root, "second.txt"), "two\n");
}

#[test]
fn destructive_hashline_precondition_rejects_replacement_after_initial_validation() {
    let (root, _workspace) = create_workspace(&[("source.txt", "one\n")]);
    let path = root.path().join("source.txt");
    let expected = compute_sha256(b"one\n");
    let identity = read_file_identity(&path, "source.txt").expect("identity");

    ensure_current_file(&path, "source.txt", &expected, &identity).expect("initial validation");
    fs::rename(&path, root.path().join("replacement.txt")).expect("move original");
    fs::write(&path, "one\n").expect("replacement");

    assert!(matches!(
        ensure_current_file(&path, "source.txt", &expected, &identity),
        Err(WorkspaceError::Stale(_))
    ));
}
