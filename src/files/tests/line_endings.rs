use crate::files::FilesState;
use crate::files::file_mutations::write_text_file;
use crate::files::hashline::types::HashlineSection;
use crate::files::patch::{apply_patch_operations, parse_structured_patch};
use crate::files::replace::replace_text;
use crate::files::tests::hashline::{apply_hashline_sections, build_range};
use crate::files::tests::workflow::{capture_context, capture_write_context};
use crate::workspace::read_file;
use crate::workspace::tests::{create_workspace, read_text};

const SOURCE: &str = "one\ntwo\rthree\nfour\n";
const WINDOWS: &str = "one\r\ntwo\nthree\r\nfour\nfive";

fn replace(source: &str, old: &str, new: &str) -> String {
    let (root, workspace) = create_workspace(&[("source.txt", source)]);
    read_file(&workspace, "source.txt", &[], None).expect("observation");
    let context = capture_context(&FilesState::new(workspace.clone()), "replace");
    replace_text(&workspace, "source.txt", old, new, true, &context).expect("replace");
    read_text(&root, "source.txt")
}

fn patch(source: &str, diff: &str) -> String {
    let (root, workspace) = create_workspace(&[("source.txt", source)]);
    read_file(&workspace, "source.txt", &[], None).expect("observation");
    let context = capture_context(&FilesState::new(workspace.clone()), "patch");
    let edits = [("update".to_owned(), Some(diff.to_owned()), None)];
    let operations = parse_structured_patch("source.txt", &edits).expect("patch");
    apply_patch_operations(&workspace, &operations, &context, "patch").expect("patch");
    read_text(&root, "source.txt")
}

fn write(source: &str, content: &str) -> String {
    let (root, workspace) = create_workspace(&[("source.txt", source)]);
    let context = capture_write_context(&FilesState::new(workspace.clone()));
    write_text_file(&workspace, "source.txt", content, &context).expect("write");
    read_text(&root, "source.txt")
}

fn apply_hashline(source: &str, statements: &[(&str, usize, usize, &[&str])]) -> String {
    let (root, workspace) = create_workspace(&[("source.txt", source)]);
    let read = read_file(&workspace, "source.txt", &[], None).expect("observation");
    let get_anchor = |line: usize| (line, read.lines[line - 1].short_hash.as_str());
    let operations = statements
        .iter()
        .map(|(kind, start, end, body)| {
            build_range(kind, get_anchor(*start), get_anchor(*end), body)
        })
        .collect();
    let section = HashlineSection {
        path: "source.txt".to_owned(),
        tag: read.observation.expect("receipt").tag,
        operations,
    };
    apply_hashline_sections(&workspace, &[section]).expect("hashline");
    read_text(&root, "source.txt")
}

#[test]
fn each_edit_mode_keeps_the_line_ending_of_each_other_line() {
    let expected = "1\ntwo\rthree\nfour\n";

    assert_eq!(replace(SOURCE, "one", "1"), expected);
    assert_eq!(patch(SOURCE, "@@\n-one\n+1\n two"), expected);
    assert_eq!(
        apply_hashline(SOURCE, &[("put_range", 1, 1, &["1"])]),
        expected
    );
    assert_eq!(write(SOURCE, "1\ntwo\nthree\nfour\n"), expected);
}

#[test]
fn a_changed_line_gets_the_line_ending_of_the_line_that_it_replaces() {
    let expected = "one\r\n2\n3\r\nfour\nfive";

    assert_eq!(replace(WINDOWS, "two\nthree", "2\n3"), expected);
    assert_eq!(patch(WINDOWS, "@@\n one\n-two\n-three\n+2\n+3"), expected);
    assert_eq!(
        apply_hashline(WINDOWS, &[("put_range", 2, 3, &["2", "3"])]),
        expected
    );
    assert_eq!(write(WINDOWS, "one\n2\n3\nfour\nfive"), expected);
}

#[test]
fn an_added_or_removed_line_moves_no_line_ending_of_another_line() {
    let added = "one\r\nnew\ntwo\nthree\r\nfour\nfive";
    let removed = "one\r\nthree\r\nfour\nfive";

    // The replaced text and the body also contain lines that do not change.
    assert_eq!(replace(WINDOWS, "one\ntwo\n", "one\nnew\ntwo\n"), added);
    assert_eq!(patch(WINDOWS, "@@\n one\n+new\n two\n three"), added);
    assert_eq!(
        apply_hashline(WINDOWS, &[("put_range", 1, 2, &["one", "new", "two"])]),
        added
    );
    assert_eq!(write(WINDOWS, "one\nnew\ntwo\nthree\nfour\nfive"), added);

    assert_eq!(replace(WINDOWS, "two\n", ""), removed);
    assert_eq!(patch(WINDOWS, "@@\n one\n-two\n three"), removed);
    assert_eq!(
        apply_hashline(WINDOWS, &[("cut_range", 2, 2, &[])]),
        removed
    );
    assert_eq!(write(WINDOWS, "one\nthree\nfour\nfive"), removed);
}

#[test]
fn an_edit_finds_its_line_among_equal_lines_with_other_line_endings() {
    let source = "same\nsame\r\nsame\nend\n";

    assert_eq!(
        apply_hashline(source, &[("cut_range", 1, 1, &[])]),
        "same\r\nsame\nend\n"
    );
    assert_eq!(
        apply_hashline(
            source,
            &[("put_range", 4, 4, &["last"]), ("cut_range", 1, 1, &[])]
        ),
        "same\r\nsame\nlast\n"
    );
}

#[test]
fn a_line_after_the_end_of_the_file_gets_the_line_ending_of_its_neighbor() {
    assert_eq!(
        apply_hashline("one\ntwo\r\nthree", &[("put_end", 1, 1, &["four", "five"])]),
        "one\ntwo\r\nthree\r\nfour\r\nfive"
    );
}

#[test]
fn a_replacement_inside_a_line_splits_it_with_its_own_line_ending() {
    assert_eq!(replace("a, b\r\nc, d\n", ", ", ",\n"), "a,\r\nb\r\nc,\nd\n");
}
