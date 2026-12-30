use crate::files::replace::replace_text;
use crate::files::tests::workflow::capture_context;
use crate::files::{EditPolicy, FilesState};
use crate::workspace::tests::{create_workspace, read_text};
use crate::workspace::{EditResult, WorkspaceError, read_file};

/// Replaces `old` in a completely read file and returns the new text of the file.
fn replace(source: &str, old: &str, new: &str) -> (Result<EditResult, WorkspaceError>, String) {
    let (root, workspace) = create_workspace(&[("source.txt", source)]);
    let files = FilesState::new(workspace.clone());
    files
        .set_edit_policy(EditPolicy {
            allow_fuzzy_replace: true,
            fuzzy_replace_threshold: 0.7,
            ..EditPolicy::default()
        })
        .expect("fuzzy policy");
    read_file(&workspace, "source.txt", &[], None).expect("observation");
    let context = capture_context(&files, "replace");
    let result = replace_text(&workspace, "source.txt", old, new, false, &context);
    (result, read_text(&root, "source.txt"))
}

#[test]
fn replace_accepts_an_old_text_that_ends_with_a_multibyte_character() {
    let (result, text) = replace("grün\nblau ü\nrot\n", "blau ü", "blue");

    assert_eq!(result.expect("replace").matching_strategy, Some("exact"));
    assert_eq!(text, "grün\nblue\nrot\n");
}

#[test]
fn fuzzy_replace_changes_the_similar_line_and_not_an_earlier_line_that_contains_its_text() {
    let (result, text) = replace(
        "x = load(user) # long comment\nload(user)\n",
        "load(usr)",
        "save()",
    );

    assert_eq!(result.expect("replace").matching_strategy, Some("fuzzy"));
    assert_eq!(text, "x = load(user) # long comment\nsave()\n");
}

#[test]
fn fuzzy_replace_of_a_text_with_a_last_line_break_keeps_the_next_line() {
    for (source, expected) in [
        ("load(user)\nkeep\n", "save()\nkeep\n"),
        ("first\nload(user)\n", "first\nsave()\n"),
        ("first\nload(user)", "first\nsave()\n"),
    ] {
        let (result, text) = replace(source, "load(usr)\n", "save()\n");

        assert_eq!(result.expect("replace").matching_strategy, Some("fuzzy"));
        assert_eq!(text, expected);
    }
}

#[test]
fn fuzzy_replace_rejects_two_equally_similar_places() {
    let source = "first value\nother\nfirst value\n";

    let (result, text) = replace(source, "first valuex", "changed");

    assert!(
        matches!(result, Err(WorkspaceError::Patch(message)) if message == "fuzzy replace candidate is ambiguous")
    );
    assert_eq!(text, source);
}
