use std::fs;

use crate::files::hashline::stage::stage_hashline_file;
use crate::workspace::tests::{create_workspace, read_text};
use crate::workspace::{WorkspaceError, read_file_identity};
use ovid_native_core::compute_sha256;

#[test]
fn a_failed_move_names_the_place_of_a_file_that_cannot_return() {
    let (root, _workspace) =
        create_workspace(&[("source.txt", "old\n"), ("destination.txt", "other\n")]);
    let target = root.path().join("source.txt");
    let identity = read_file_identity(&target, "source.txt").expect("identity");
    let digest = compute_sha256(b"old\n");
    let staged = stage_hashline_file(&target, "source.txt", &digest, identity, None);
    fs::write(&target, "newer\n").expect("a new file takes the old path");

    let moved = staged.expect("staged").move_to(
        &root.path().join("destination.txt"),
        "destination.txt",
        None,
    );

    let Err(WorkspaceError::PartialCommit {
        landed, pending, ..
    }) = moved
    else {
        panic!("expected a partial commit, got {moved:?}");
    };
    let place = pending[0]
        .strip_prefix("source.txt (the file is now ")
        .and_then(|rest| rest.strip_suffix(')'))
        .expect("place");
    assert!(landed.is_empty());
    assert_eq!(read_text(&root, place), "old\n");
    assert_eq!(read_text(&root, "source.txt"), "newer\n");
}
