use ovid_native_core::Workspace;
use tempfile::TempDir;

use super::build_request;
use crate::command::execute;

#[test]
fn command_runs_in_a_cwd_outside_the_root() {
    let root = TempDir::new().expect("root directory should exist");
    let outside = TempDir::new().expect("outside directory should exist");
    let workspace = Workspace::new(root.path().to_str().expect("path should be UTF-8"), None)
        .expect("workspace should exist");
    let mut request = build_request("printf '%s' \"$PWD\"");
    request.cwd = Some(outside.path().display().to_string());

    let result = execute(&workspace, request).expect("command should run");

    let canonical = outside
        .path()
        .canonicalize()
        .expect("outside directory should resolve");
    assert_eq!(
        result.tail,
        dunce::simplified(&canonical).display().to_string()
    );
    assert_eq!(result.exit_code, Some(0));
}
