use std::fs;
use std::path::PathBuf;

use ovid_native_core::Cancellation;
use tempfile::TempDir;

use crate::ast::AstError;
use crate::ast::rewrite::{apply, preview};
use crate::ast::search::search;
use crate::ast::types::{
    Limits, NativeAstCancellation, RewriteRequest, ScanOptions, SearchRequest, SourceScope,
};

fn create_cancellation() -> Cancellation {
    NativeAstCancellation::new().token()
}

fn build_scope(paths: &[&str], language: Option<&str>) -> SourceScope {
    SourceScope {
        scan: ScanOptions {
            paths: paths.iter().map(|path| (*path).to_owned()).collect(),
            include_hidden: false,
            respect_gitignore: true,
            exclude_directories: vec!["node_modules".to_owned()],
        },
        language: language.map(str::to_owned),
        strictness: "smart".to_owned(),
        limits: Limits {
            max_matches: 100,
            max_files: 100,
            max_file_bytes: 100_000,
            max_replacements: 100,
            max_changed_files: 100,
        },
        cancellation: create_cancellation(),
    }
}

fn build_search_request(pattern: &str, paths: &[&str]) -> SearchRequest {
    SearchRequest {
        pattern: pattern.to_owned(),
        scope: build_scope(paths, None),
        offset: 0,
        limit: 50,
        include_captures: true,
    }
}

fn create_workspace() -> TempDir {
    tempfile::tempdir().expect("temporary workspace")
}

fn canonicalize_root(root: &TempDir) -> PathBuf {
    root.path().canonicalize().expect("canonical workspace")
}

#[test]
fn search_matches_structure_captures_and_utf8_ranges() {
    let root = create_workspace();
    fs::write(
        root.path().join("sample.py"),
        "é = 1\nprint(é)\n# print(ignored)\ntext = 'print(ignored)'\n",
    )
    .expect("source file");

    let result = search(
        &canonicalize_root(&root),
        build_search_request("print($A)", &["."]),
    )
    .expect("search");

    assert_eq!(result.1, 1);
    assert_eq!(result.0[0].2, "print(é)");
    assert_eq!(result.0[0].3, ((2, 1, 7), (2, 9, 16)));
    assert_eq!(result.0[0].4[0].0, "A");
    assert_eq!(result.0[0].4[0].1, "é");
}

#[test]
fn search_supports_variadic_repeated_and_pagination() {
    let root = create_workspace();
    fs::write(
        root.path().join("sample.js"),
        "same(a, a);\nsame(a, b);\ncall(1, 2, 3);\nsame(c, c);\n",
    )
    .expect("source file");
    let repeated = search(
        &canonicalize_root(&root),
        build_search_request("same($A, $A)", &["sample.js"]),
    )
    .expect("search");
    assert_eq!(repeated.1, 2);

    let variadic = search(
        &canonicalize_root(&root),
        build_search_request("call($$$ARGS)", &["sample.js"]),
    )
    .expect("search");
    assert_eq!(variadic.0[0].4[0].1, "1, 2, 3");

    let mut paged = build_search_request("same($A, $A)", &["sample.js"]);
    paged.offset = 1;
    paged.limit = 1;
    let paged = search(&canonicalize_root(&root), paged).expect("search");
    assert_eq!(paged.1, 2);
    assert_eq!(paged.0[0].2, "same(c, c)");
    assert!(!paged.5);
}

#[test]
fn search_reports_unsupported_parse_and_file_limits() {
    let root = create_workspace();
    fs::write(root.path().join("notes.txt"), "print(value)\n").expect("text file");
    fs::write(root.path().join("broken.py"), "def broken(\n").expect("broken source");
    let result = search(
        &canonicalize_root(&root),
        build_search_request("print($A)", &["."]),
    )
    .expect("search");
    assert_eq!(result.4, 1);
    assert_eq!(result.6[0].2, "parse_error");

    fs::write(root.path().join("other.py"), "print(1)\n").expect("second file");
    let mut request = build_search_request("print($A)", &["."]);
    request.scope.limits.max_files = 1;
    assert!(matches!(
        search(&canonicalize_root(&root), request),
        Err(AstError::Limit(_))
    ));
}

#[test]
fn scanner_respects_hidden_gitignore_and_path_containment() {
    let root = create_workspace();
    fs::create_dir(root.path().join(".git")).expect("git directory");
    fs::write(root.path().join(".gitignore"), "ignored.py\n").expect("gitignore");
    fs::write(root.path().join("ignored.py"), "print(1)\n").expect("ignored file");
    fs::write(root.path().join(".hidden.py"), "print(2)\n").expect("hidden file");
    fs::write(root.path().join("visible.py"), "print(3)\n").expect("visible file");
    let result = search(
        &canonicalize_root(&root),
        build_search_request("print($A)", &["."]),
    )
    .expect("search");
    assert_eq!(result.1, 1);
    assert_eq!(result.0[0].0, "visible.py");

    let request = build_search_request("print($A)", &["../outside.py"]);
    assert!(matches!(
        search(&canonicalize_root(&root), request),
        Err(AstError::Path(_))
    ));
}

#[cfg(unix)]
#[test]
fn scanner_rejects_symlink_escape() {
    use std::os::unix::fs::symlink;

    let root = create_workspace();
    let outside = create_workspace();
    fs::write(outside.path().join("outside.py"), "print(1)\n").expect("outside file");
    symlink(
        outside.path().join("outside.py"),
        root.path().join("linked.py"),
    )
    .expect("symlink");
    let request = build_search_request("print($A)", &["linked.py"]);
    assert!(matches!(
        search(&canonicalize_root(&root), request),
        Err(AstError::Path(_))
    ));
}

#[test]
fn preview_deduplicates_edits_and_applies_in_reverse_order() {
    let root = create_workspace();
    fs::write(root.path().join("sample.py"), "print(1)\nprint(2)\n").expect("source file");
    let request = RewriteRequest {
        operations: vec![
            ("print($A)".to_owned(), "log($A)".to_owned()),
            ("print($A)".to_owned(), "log($A)".to_owned()),
        ],
        scope: build_scope(&["sample.py"], Some("python")),
    };
    let result = preview(&canonicalize_root(&root), request).expect("preview");
    assert_eq!(result.3, 2);
    assert_eq!(result.1.len(), 2);
    assert_eq!(
        fs::read_to_string(root.path().join("sample.py")).expect("original"),
        "print(1)\nprint(2)\n"
    );

    let applied = apply(
        &canonicalize_root(&root),
        result.0.inner,
        &create_cancellation(),
    )
    .expect("apply");
    assert_eq!(applied.1, 2);
    assert_eq!(
        fs::read_to_string(root.path().join("sample.py")).expect("updated"),
        "log(1)\nlog(2)\n"
    );
}

#[test]
fn preview_rejects_divergent_overlap_and_limits() {
    let root = create_workspace();
    fs::write(root.path().join("sample.py"), "print(1)\n").expect("source file");
    let mut request = RewriteRequest {
        operations: vec![
            ("print($A)".to_owned(), "log($A)".to_owned()),
            ("$F($A)".to_owned(), "trace($A)".to_owned()),
        ],
        scope: build_scope(&["sample.py"], Some("python")),
    };
    assert!(matches!(
        preview(&canonicalize_root(&root), request.clone()),
        Err(AstError::Pattern(_))
    ));
    request.operations.pop();
    request.scope.limits.max_replacements = 0;
    assert!(matches!(
        preview(&canonicalize_root(&root), request),
        Err(AstError::Limit(_))
    ));
}

#[test]
fn apply_rejects_stale_content_before_writing() {
    let root = create_workspace();
    fs::write(root.path().join("one.py"), "print(1)\n").expect("first source");
    fs::write(root.path().join("two.py"), "print(2)\n").expect("second source");
    let request = RewriteRequest {
        operations: vec![("print($A)".to_owned(), "log($A)".to_owned())],
        scope: build_scope(&["."], Some("python")),
    };
    let result = preview(&canonicalize_root(&root), request).expect("preview");
    fs::write(root.path().join("two.py"), "print(3)\n").expect("stale source");
    assert!(matches!(
        apply(
            &canonicalize_root(&root),
            result.0.inner,
            &create_cancellation()
        ),
        Err(AstError::Stale(_))
    ));
    assert_eq!(
        fs::read_to_string(root.path().join("one.py")).expect("unchanged"),
        "print(1)\n"
    );
}

#[test]
fn cancellation_stops_search_before_work() {
    let root = create_workspace();
    fs::write(root.path().join("sample.py"), "print(1)\n").expect("source file");
    let cancellation = NativeAstCancellation::new();
    let mut request = build_search_request("print($A)", &["sample.py"]);
    request.scope.cancellation = cancellation.token();
    cancellation.cancel();

    assert!(matches!(
        search(&canonicalize_root(&root), request),
        Err(AstError::Cancelled)
    ));
}

#[test]
fn strictness_mapping_accepts_the_public_contract() {
    for value in ["cst", "smart", "ast", "relaxed", "signature", "template"] {
        assert!(crate::ast::language::parse_strictness(value).is_ok());
    }
    assert!(matches!(
        crate::ast::language::parse_strictness("unknown"),
        Err(AstError::Configuration(_))
    ));
}
