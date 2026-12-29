use std::fs;
use std::path::PathBuf;

use ovid_native_core::Cancellation;
use tempfile::TempDir;

use crate::ast::AstError;
use crate::ast::language::parse_strictness;
use crate::ast::rewrite::{apply, preview};
use crate::ast::search::search;
use crate::ast::types::{Limits, RewriteRequest, ScanOptions, SearchRequest, SourceScope};
use crate::line_index::{SourcePosition, SourceRange};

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
        cancellation: Cancellation::new(),
    }
}

fn build_search_request(pattern: &str, path: &str) -> SearchRequest {
    SearchRequest {
        pattern: pattern.to_owned(),
        scope: build_scope(&[path], None),
        offset: 0,
        limit: 50,
        include_captures: true,
    }
}

fn create_workspace(files: &[(&str, &str)]) -> (TempDir, PathBuf) {
    let folder = tempfile::tempdir().expect("temporary workspace");
    for (path, text) in files {
        fs::write(folder.path().join(path), text).expect("source file");
    }
    let root = folder.path().canonicalize().expect("canonical workspace");
    (folder, root)
}

#[test]
fn search_matches_structure_captures_and_utf8_ranges() {
    let (_folder, root) = create_workspace(&[(
        "sample.py",
        "é = 1\nprint(é)\n# print(ignored)\ntext = 'print(ignored)'\n",
    )]);

    let result = search(&root, &build_search_request("print($A)", ".")).expect("search");

    assert_eq!(result.total_matches, 1);
    let matched = &result.matches[0];
    assert_eq!(matched.text, "print(é)");
    assert_eq!(
        matched.range,
        SourceRange {
            start: SourcePosition {
                line: 2,
                column: 1,
                byte_offset: 7,
            },
            end: SourcePosition {
                line: 2,
                column: 9,
                byte_offset: 16,
            },
        }
    );
    assert_eq!(matched.captures[0].name, "A");
    assert_eq!(matched.captures[0].text, "é");
}

#[test]
fn search_supports_variadic_repeated_and_pagination() {
    let (_folder, root) = create_workspace(&[(
        "sample.js",
        "same(a, a);\nsame(a, b);\ncall(1, 2, 3);\nsame(c, c);\n",
    )]);
    let mut request = build_search_request("same($A, $A)", "sample.js");

    let repeated = search(&root, &request).expect("search");
    let variadic =
        search(&root, &build_search_request("call($$$ARGS)", "sample.js")).expect("search");
    request.offset = 1;
    request.limit = 1;
    let paged = search(&root, &request).expect("search");

    assert_eq!(repeated.total_matches, 2);
    assert_eq!(variadic.matches[0].captures[0].text, "1, 2, 3");
    assert_eq!(paged.total_matches, 2);
    assert_eq!(paged.matches[0].text, "same(c, c)");
    assert!(!paged.truncated);
}

#[test]
fn search_reports_unsupported_parse_and_file_limits() {
    let (_folder, root) = create_workspace(&[
        ("notes.txt", "print(value)\n"),
        ("broken.py", "def broken(\n"),
    ]);
    let mut request = build_search_request("print($A)", ".");

    let result = search(&root, &request).expect("search");
    fs::write(root.join("other.py"), "print(1)\n").expect("second file");
    request.scope.limits.max_files = 1;
    let limited = search(&root, &request);

    assert_eq!(result.unsupported_files, 1);
    assert_eq!(result.issues[0].kind, "parse_error");
    assert!(matches!(limited, Err(AstError::Limit(_))));
}

#[test]
fn scanner_respects_hidden_gitignore_and_path_containment() {
    let (_folder, root) = create_workspace(&[
        (".gitignore", "ignored.py\n"),
        ("ignored.py", "print(1)\n"),
        (".hidden.py", "print(2)\n"),
        ("visible.py", "print(3)\n"),
    ]);
    fs::create_dir(root.join(".git")).expect("git directory");

    let result = search(&root, &build_search_request("print($A)", ".")).expect("search");
    let outside = search(&root, &build_search_request("print($A)", "../outside.py"));

    assert_eq!(result.total_matches, 1);
    assert_eq!(result.matches[0].path, "visible.py");
    assert!(matches!(outside, Err(AstError::Path(_))));
}

#[test]
fn preview_deduplicates_edits_and_applies_in_reverse_order() {
    let (_folder, root) = create_workspace(&[("sample.py", "print(1)\nprint(2)\n")]);
    let request = RewriteRequest {
        operations: vec![
            ("print($A)".to_owned(), "log($A)".to_owned()),
            ("print($A)".to_owned(), "log($A)".to_owned()),
        ],
        scope: build_scope(&["sample.py"], Some("python")),
    };

    let result = preview(&root, &request).expect("preview");
    assert_eq!(result.total_replacements, 2);
    assert_eq!(result.changes.len(), 2);
    assert_eq!(
        fs::read_to_string(root.join("sample.py")).expect("original"),
        "print(1)\nprint(2)\n"
    );

    let applied = apply(&root, &result.computation, &Cancellation::new()).expect("apply");
    assert_eq!(applied.total_replacements, 2);
    assert_eq!(
        fs::read_to_string(root.join("sample.py")).expect("updated"),
        "log(1)\nlog(2)\n"
    );
}

#[test]
fn preview_rejects_divergent_overlap_and_limits() {
    let (_folder, root) = create_workspace(&[("sample.py", "print(1)\n")]);
    let mut request = RewriteRequest {
        operations: vec![
            ("print($A)".to_owned(), "log($A)".to_owned()),
            ("$F($A)".to_owned(), "trace($A)".to_owned()),
        ],
        scope: build_scope(&["sample.py"], Some("python")),
    };

    let overlap = preview(&root, &request);
    request.operations.pop();
    request.scope.limits.max_replacements = 0;
    let limited = preview(&root, &request);

    assert!(matches!(overlap, Err(AstError::Pattern(_))));
    assert!(matches!(limited, Err(AstError::Limit(_))));
}

#[test]
fn cancellation_stops_search_before_work() {
    let (_folder, root) = create_workspace(&[("sample.py", "print(1)\n")]);
    let request = build_search_request("print($A)", "sample.py");
    request.scope.cancellation.cancel();

    assert!(matches!(search(&root, &request), Err(AstError::Cancelled)));
}

#[test]
fn strictness_mapping_accepts_the_public_contract() {
    for value in ["cst", "smart", "ast", "relaxed", "signature", "template"] {
        assert!(parse_strictness(value).is_ok());
    }
    assert!(matches!(
        parse_strictness("unknown"),
        Err(AstError::Configuration(_))
    ));
}
