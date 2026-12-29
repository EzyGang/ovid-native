use crate::files::patch::{list_patch_paths, parse_apply_patch};
use crate::workspace::WorkspaceError;

#[test]
fn patch_paths_include_each_header_of_input_that_the_patch_parser_rejects() {
    let input = "*** Begin Patch\r\n*** Update File: a.txt\r\n*** Move to: b.txt\r\n@@\r\n-*** Delete File: body.txt\r\n*** Add File: c.txt\r\nno plus sign\r\n*** Move to: d.txt\r\n*** End Patch\r\n";

    assert!(matches!(
        parse_apply_patch(input),
        Err(WorkspaceError::Patch(_))
    ));
    assert_eq!(
        list_patch_paths(input).expect("patch paths"),
        ["a.txt", "b.txt", "c.txt", "d.txt"]
    );
}

#[test]
fn patch_paths_fail_when_a_header_or_the_envelope_is_unknown() {
    for input in [
        "",
        "*** Begin Patch",
        "*** Begin Patch\n*** Add File: a.txt\n+a",
        "*** Begin Patch\n*** Add File: a.txt\n+a\n*** Copy File: b.txt\n*** End Patch",
    ] {
        assert!(matches!(
            list_patch_paths(input),
            Err(WorkspaceError::Patch(_))
        ));
    }
}
