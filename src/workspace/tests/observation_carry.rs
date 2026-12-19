use std::fs;

use ovid_native_core::{LineRange, Workspace};

use super::hashline::{apply_hashline_sections, build_put_range};
use super::hashline_rejection::{build_source, compute_hash, reject};
use super::workflow::{capture_context, capture_write_context};
use crate::files::FilesState;
use crate::workspace::hashline_types::HashlineSection;
use crate::workspace::{
    EditResult, apply_patch_operations, create_text_file, parse_apply_patch, read_file,
    replace_text,
};

fn build_edit(tag: &str, line: usize, text: &str, body: &[&str]) -> HashlineSection {
    let hash = compute_hash(text);
    HashlineSection {
        path: "source.txt".to_owned(),
        tag: tag.to_owned(),
        operations: vec![build_put_range(line, &hash, line, &hash, body)],
    }
}

fn edit(workspace: &Workspace, section: HashlineSection) -> EditResult {
    apply_hashline_sections(workspace, &[section]).expect("Hashline edit")
}

fn get_tag(result: &EditResult) -> String {
    result.post_edit_sources[0].observation.tag.clone()
}

fn read_lines(root: &tempfile::TempDir) -> Vec<String> {
    fs::read_to_string(root.path().join("source.txt"))
        .expect("source")
        .lines()
        .map(str::to_owned)
        .collect()
}

#[test]
fn hashline_edits_after_a_complete_read_accept_the_newest_tag_on_unchanged_lines() {
    let root = tempfile::tempdir().expect("workspace");
    fs::write(root.path().join("source.txt"), build_source(50)).expect("source");
    let workspace = Workspace::new(&root.path().to_string_lossy(), None).expect("workspace");
    let read = read_file(&workspace, "source.txt", &[], None).expect("complete read");
    let tag = read.observation.expect("receipt").tag;

    let inserted = edit(
        &workspace,
        build_edit(&tag, 10, "line 10", &["new 10", "a", "b", "c"]),
    );
    let after_line = edit(
        &workspace,
        build_edit(&get_tag(&inserted), 43, "line 40", &["new 40"]),
    );
    let before_line = edit(
        &workspace,
        build_edit(&get_tag(&after_line), 5, "line 5", &["new 5"]),
    );

    assert!(
        inserted.post_edit_sources[0]
            .observation
            .complete_presentation
    );
    assert!(
        before_line.post_edit_sources[0]
            .observation
            .complete_presentation
    );
    let lines = read_lines(&root);
    assert_eq!(lines.len(), 53);
    assert_eq!(
        [&lines[4], &lines[9], &lines[12], &lines[42], &lines[43]],
        ["new 5", "new 10", "c", "new 40", "line 41"]
    );
}

#[test]
fn hashline_edit_after_a_ranged_read_does_not_authorize_unread_lines() {
    let root = tempfile::tempdir().expect("workspace");
    fs::write(root.path().join("source.txt"), build_source(50)).expect("source");
    let workspace = Workspace::new(&root.path().to_string_lossy(), None).expect("workspace");
    let read = read_file(
        &workspace,
        "source.txt",
        &[LineRange { start: 1, end: 20 }],
        None,
    )
    .expect("ranged read");
    let tag = read.observation.expect("receipt").tag;

    let edited = edit(&workspace, build_edit(&tag, 10, "line 10", &["new 10"]));
    let (message, _, _) = reject(
        &workspace,
        build_edit(&get_tag(&edited), 40, "line 40", &["new 40"]),
    );

    assert!(
        !edited.post_edit_sources[0]
            .observation
            .complete_presentation
    );
    assert_eq!(message, "workspace line was not observed: source.txt:40");
    edit(
        &workspace,
        build_edit(&get_tag(&edited), 15, "line 15", &["new 15"]),
    );
    assert_eq!(read_lines(&root)[14], "new 15");
}

#[test]
fn hashline_edit_does_not_carry_lines_that_changed_after_the_read() {
    let root = tempfile::tempdir().expect("workspace");
    let path = root.path().join("source.txt");
    fs::write(&path, build_source(50)).expect("source");
    let workspace = Workspace::new(&root.path().to_string_lossy(), None).expect("workspace");
    let read = read_file(&workspace, "source.txt", &[], None).expect("complete read");
    let tag = read.observation.expect("receipt").tag;
    fs::write(
        &path,
        build_source(50).replace("line 30\n", "external 30\n"),
    )
    .expect("change");

    let edited = edit(&workspace, build_edit(&tag, 10, "line 10", &["new 10"]));
    let new_tag = get_tag(&edited);
    let (unseen, _, _) = reject(
        &workspace,
        build_edit(&new_tag, 30, "external 30", &["new 30"]),
    );
    let current = fs::read_to_string(&path).expect("source");
    fs::write(&path, current.replace("line 40\n", "external 40\n")).expect("change");
    let (changed, _, _) = reject(
        &workspace,
        build_edit(&new_tag, 40, "external 40", &["new 40"]),
    );

    assert!(
        !edited.post_edit_sources[0]
            .observation
            .complete_presentation
    );
    assert_eq!(unseen, "workspace line was not observed: source.txt:30");
    assert_eq!(changed, "observed workspace line changed: source.txt:40");
}

#[test]
fn replace_after_a_write_and_an_edit_keeps_unchanged_lines_observed() {
    let root = tempfile::tempdir().expect("workspace");
    let workspace = Workspace::new(&root.path().to_string_lossy(), None).expect("workspace");
    let files = FilesState::new(workspace.clone());
    create_text_file(
        &workspace,
        "source.txt",
        &build_source(50),
        false,
        &capture_write_context(&files),
    )
    .expect("write");
    let context = capture_context(&files, "replace");

    replace_text(
        &workspace,
        "source.txt",
        "line 10\n",
        "a\nb\nc\nline 10\n",
        false,
        &context,
    )
    .expect("first replace");
    let result = replace_text(
        &workspace,
        "source.txt",
        "line 40\n",
        "new 40\n",
        false,
        &context,
    )
    .expect("second replace");

    assert!(
        result.post_edit_sources[0]
            .observation
            .complete_presentation
    );
    assert_eq!(read_lines(&root)[42], "new 40");
}

#[test]
fn patch_update_keeps_unchanged_lines_under_the_newest_tag() {
    let root = tempfile::tempdir().expect("workspace");
    fs::write(root.path().join("source.txt"), build_source(50)).expect("source");
    let workspace = Workspace::new(&root.path().to_string_lossy(), None).expect("workspace");
    read_file(&workspace, "source.txt", &[], None).expect("complete read");
    let operations = parse_apply_patch(
        "*** Begin Patch\n*** Update File: source.txt\n@@\n line 9\n-line 10\n+new 10\n+extra\n line 11\n*** End Patch",
    )
    .expect("apply patch");

    let patched = apply_patch_operations(
        &workspace,
        &operations,
        &capture_context(&FilesState::new(workspace.clone()), "apply_patch"),
        "apply_patch",
    )
    .expect("patch");
    edit(
        &workspace,
        build_edit(&get_tag(&patched), 41, "line 40", &["new 40"]),
    );

    let lines = read_lines(&root);
    assert_eq!([&lines[10], &lines[40]], ["extra", "new 40"]);
}
