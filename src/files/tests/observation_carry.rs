use std::fs;

use ovid_native_core::{LineRange, Workspace};
use tempfile::TempDir;

use crate::files::FilesState;
use crate::files::file_mutations::write_text_file;
use crate::files::hashline::types::HashlineSection;
use crate::files::patch::{apply_patch_operations, parse_apply_patch};
use crate::files::replace::replace_text;
use crate::files::tests::hashline::{apply_hashline_sections, build_range};
use crate::files::tests::hashline_rejection::reject;
use crate::files::tests::workflow::{capture_context, capture_write_context};
use crate::workspace::line_hash::format_line_hash;
use crate::workspace::tests::{build_source, create_workspace, read_text};
use crate::workspace::{EditResult, read_file};

/// Returns a workspace with a file of 50 lines and the tag of a read of `ranges`.
fn read_source(ranges: &[LineRange]) -> (TempDir, Workspace, String) {
    let (root, workspace) = create_workspace(&[("source.txt", &build_source(50))]);
    let read = read_file(&workspace, "source.txt", ranges, None).expect("read");
    let tag = read.observation.expect("receipt").tag;
    (root, workspace, tag)
}

fn build_edit(tag: &str, line: usize, text: &str, body: &[&str]) -> HashlineSection {
    let hash = format_line_hash(text);
    let anchor = (line, hash.as_str());
    HashlineSection {
        path: "source.txt".to_owned(),
        tag: tag.to_owned(),
        operations: vec![build_range("put_range", anchor, anchor, body)],
    }
}

/// Returns the new tag and whether it covers the complete file.
fn edit(workspace: &Workspace, section: HashlineSection) -> (String, bool) {
    get_observation(&apply_hashline_sections(workspace, &[section]).expect("Hashline edit"))
}

fn get_observation(result: &EditResult) -> (String, bool) {
    let observation = &result.post_edit_sources[0].observation;
    (observation.tag.clone(), observation.complete_presentation)
}

fn read_lines(root: &TempDir) -> Vec<String> {
    let text = read_text(root, "source.txt");
    text.lines().map(str::to_owned).collect()
}

#[test]
fn hashline_edits_after_a_complete_read_accept_the_newest_tag_on_unchanged_lines() {
    let (root, workspace, tag) = read_source(&[]);

    let (tag, is_complete) = edit(
        &workspace,
        build_edit(&tag, 10, "line 10", &["new 10", "a", "b", "c"]),
    );
    let (tag, _) = edit(&workspace, build_edit(&tag, 43, "line 40", &["new 40"]));
    let (_, is_still_complete) = edit(&workspace, build_edit(&tag, 5, "line 5", &["new 5"]));

    assert!(is_complete);
    assert!(is_still_complete);
    let lines = read_lines(&root);
    assert_eq!(lines.len(), 53);
    assert_eq!(
        [&lines[4], &lines[9], &lines[12], &lines[42], &lines[43]],
        ["new 5", "new 10", "c", "new 40", "line 41"]
    );
}

#[test]
fn hashline_edit_after_a_ranged_read_does_not_authorize_unread_lines() {
    let (root, workspace, tag) = read_source(&[LineRange { start: 1, end: 20 }]);

    let (tag, is_complete) = edit(&workspace, build_edit(&tag, 10, "line 10", &["new 10"]));
    let (message, _, _) = reject(&workspace, build_edit(&tag, 40, "line 40", &["new 40"]));

    assert!(!is_complete);
    assert_eq!(message, "workspace line was not observed: source.txt:40");
    edit(&workspace, build_edit(&tag, 15, "line 15", &["new 15"]));
    assert_eq!(read_lines(&root)[14], "new 15");
}

#[test]
fn hashline_edit_does_not_carry_lines_that_changed_after_the_read() {
    let (root, workspace, tag) = read_source(&[]);
    let change_line = |old: &str, new: &str| {
        let changed = read_text(&root, "source.txt").replace(old, new);
        fs::write(root.path().join("source.txt"), changed).expect("external change");
    };
    change_line("line 30\n", "external 30\n");

    let (tag, is_complete) = edit(&workspace, build_edit(&tag, 10, "line 10", &["new 10"]));
    let (unseen, _, _) = reject(&workspace, build_edit(&tag, 30, "external 30", &["new 30"]));
    change_line("line 40\n", "external 40\n");
    let (changed, _, _) = reject(&workspace, build_edit(&tag, 40, "external 40", &["new 40"]));

    assert!(!is_complete);
    assert_eq!(unseen, "workspace line was not observed: source.txt:30");
    assert_eq!(changed, "observed workspace line changed: source.txt:40");
}

#[test]
fn replace_after_a_write_and_an_edit_keeps_unchanged_lines_observed() {
    let (root, workspace) = create_workspace(&[]);
    let files = FilesState::new(workspace.clone());
    let write_context = capture_write_context(&files);
    write_text_file(&workspace, "source.txt", &build_source(50), &write_context).expect("write");
    let context = capture_context(&files, "replace");
    let replace = |old: &str, new: &str| {
        replace_text(&workspace, "source.txt", old, new, false, &context).expect("replace")
    };

    replace("line 10\n", "a\nb\nc\nline 10\n");
    let result = replace("line 40\n", "new 40\n");

    assert!(get_observation(&result).1);
    assert_eq!(read_lines(&root)[42], "new 40");
}

#[test]
fn patch_update_keeps_unchanged_lines_under_the_newest_tag() {
    let (root, workspace, _) = read_source(&[]);
    let operations = parse_apply_patch(
        "*** Begin Patch\n*** Update File: source.txt\n@@\n line 9\n-line 10\n+new 10\n+extra\n line 11\n*** End Patch",
    )
    .expect("apply patch");
    let context = capture_context(&FilesState::new(workspace.clone()), "apply_patch");

    let patched = apply_patch_operations(&workspace, &operations, &context, "apply_patch");
    let (tag, _) = get_observation(&patched.expect("patch"));
    edit(&workspace, build_edit(&tag, 41, "line 40", &["new 40"]));

    let lines = read_lines(&root);
    assert_eq!([&lines[10], &lines[40]], ["extra", "new 40"]);
}
