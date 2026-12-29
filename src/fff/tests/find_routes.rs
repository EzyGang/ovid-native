use crate::fff::tests::{create_folder, create_workspace, format_path, run_find};

#[test]
fn find_files_pages_absolute_workspace_paths_before_outside_folders() {
    let (workspace, engine) = create_workspace(&[
        ("credential_resolver.py", "x\n"),
        ("nested/inner_resolver.py", "x\n"),
    ]);
    let outside = create_folder(&[
        ("musicxml/xmlToM21.py", "x\n"),
        ("musicxml/notes.txt", "x\n"),
    ]);
    let (root, other) = (format_path(&workspace), format_path(&outside));
    let mixed = [format!("{other}/musicxml"), format!("{root}/nested")];

    let first = run_find(&engine, "resolver", &mixed, (0, 1));
    let second = run_find(&engine, "xmltom21", &mixed, (0, 1));
    let glob = run_find(&engine, "notes", &[format!("{other}/**/*.txt")], (0, 1));
    let next = run_find(&engine, "", &mixed, (1, 1));

    assert_eq!(first.matches[0].path, "nested/inner_resolver.py");
    assert_eq!(first.next_offset, None);
    assert_eq!(
        second.matches[0].path,
        format!("{other}/musicxml/xmlToM21.py")
    );
    assert_eq!(glob.matches[0].path, format!("{other}/musicxml/notes.txt"));
    assert!(next.matches[0].path.starts_with(&other));
    assert_eq!(next.total_matches, 3);
}
