use std::fs;

use ovid_native_core::NormalizedText;

use crate::files::FilesState;
use crate::workspace::WorkspaceError;
use crate::workspace::change::{LandedChange, commit_journaled};
use crate::workspace::journal::JournalEntry;
use crate::workspace::tests::create_workspace;
use crate::workspace::tests::workflow::capture_context;

type BuildError = fn() -> WorkspaceError;

#[test]
fn a_stop_after_the_first_landed_file_names_the_landed_and_pending_files() {
    let build_partial_commit = || WorkspaceError::PartialCommit {
        landed: vec!["moved.txt".to_owned()],
        pending: vec!["second.txt".to_owned()],
        changes: Vec::new(),
    };
    // The case without a failure cancels the mutation after the first file.
    let cases: [(Option<BuildError>, &[&str]); 3] = [
        (None, &["first.txt"]),
        (
            Some(|| WorkspaceError::Write("disk".to_owned())),
            &["first.txt"],
        ),
        (Some(build_partial_commit), &["first.txt", "moved.txt"]),
    ];

    for (failure, expected_landed) in cases {
        let (root, workspace) = create_workspace(&[]);
        let context = capture_context(&FilesState::new(workspace.clone()), "apply_patch");
        let error = commit_journaled(
            &workspace,
            &context,
            vec!["first.txt", "second.txt", "third.txt"],
            |path| (JournalEntry::new("create", path, None, None, None), None),
            |path, _staging| {
                if path == "second.txt"
                    && let Some(build_error) = failure
                {
                    return Err(build_error());
                }
                if failure.is_none() {
                    context.cancellation.cancel();
                }
                fs::write(root.path().join(path), "content\n").expect("file");
                Ok(LandedChange {
                    path: path.to_owned(),
                    operation: "create",
                    destination: None,
                    before_sha256: None,
                    text: Some(NormalizedText::from_replacement("content\n")),
                    shown: None,
                    carried: None,
                    diff: None,
                })
            },
        )
        .expect_err("partial commit");

        let WorkspaceError::PartialCommit {
            landed,
            pending,
            changes,
        } = error
        else {
            panic!("expected a partial commit, got {error:?}");
        };
        assert_eq!(landed, expected_landed);
        assert_eq!(pending, ["second.txt", "third.txt"]);
        assert_eq!(changes.len(), 1);
        assert_eq!(changes[0].path, "first.txt");
        assert!(!root.path().join("second.txt").exists());
    }
}
