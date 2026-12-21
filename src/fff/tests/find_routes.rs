use crate::fff::engine::NativeFffEngine;
use crate::fff::find::find;
use crate::fff::tests::{build_constraints, create_outside, create_workspace};
use crate::fff::types::{FffFindRequest, NativeFffFindResult};

#[test]
fn find_files_pages_absolute_workspace_paths_before_outside_folders() {
    let (workspace, engine) = create_workspace(&[
        ("credential_resolver.py", "x\n"),
        ("nested/inner_resolver.py", "x\n"),
    ]);
    let outside = create_outside(&[
        ("musicxml/xmlToM21.py", "x\n"),
        ("musicxml/notes.txt", "x\n"),
    ]);
    let (root, other) = (workspace.path().display(), outside.path().display());
    let mixed = [format!("{other}/musicxml"), format!("{root}/nested")];

    let first = find_page(&engine, "resolver", &mixed, 0);
    let second = find_page(&engine, "xmltom21", &mixed, 0);
    let glob = find_page(&engine, "notes", &[format!("{other}/**/*.txt")], 0);
    let next = find_page(&engine, "", &mixed, 1);

    assert_eq!(
        (first.0[0].0.as_str(), first.2),
        ("nested/inner_resolver.py", None)
    );
    assert_eq!(second.0[0].0, format!("{other}/musicxml/xmlToM21.py"));
    assert_eq!(glob.0[0].0, format!("{other}/musicxml/notes.txt"));
    assert_eq!(
        (next.0[0].0.starts_with(&other.to_string()), next.1),
        (true, 3)
    );
}

fn find_page(
    engine: &NativeFffEngine,
    query: &str,
    include: &[String],
    offset: usize,
) -> NativeFffFindResult {
    let mut constraints = build_constraints();
    constraints.include = include.to_vec();
    let request = FffFindRequest {
        query: query.to_owned(),
        constraints,
        kind: "file".to_owned(),
        offset,
        limit: 1,
    };
    find(&engine.inner, request).unwrap()
}
