use crate::fff::FffError;
use crate::fff::engine::NativeFffEngine;
use crate::fff::grep::grep;
use crate::fff::multi_grep::grep_multiple;
use crate::fff::tests::{build_constraints, create_outside, create_workspace, format_path};
use crate::fff::types::{FffGrepRequest, FffMultiGrepRequest, NativeFffGrepResult};

#[test]
fn absolute_workspace_include_paths_search_the_index() {
    let (workspace, engine) = create_workspace(&[
        ("filter.py", "SCRIPT_MARKUP = 1\n"),
        ("other.py", "SCRIPT_MARKUP = 2\n"),
        ("nested/inner.py", "SCRIPT_MARKUP = 3\n"),
    ]);
    let root = format_path(&workspace);

    let file = search(
        &engine,
        "SCRIPT_MARKUP|EVENT_HANDLER",
        "auto",
        &[format!("{root}/filter.py")],
    );
    let folder = search(
        &engine,
        "SCRIPT_MARKUP",
        "plain",
        &[format!("{root}/nested")],
    );

    assert_eq!(collect_paths(&file.unwrap()), ["filter.py"]);
    assert_eq!(collect_paths(&folder.unwrap()), ["nested/inner.py"]);
}

#[test]
fn include_paths_start_at_the_root_and_limit_every_search() {
    let (_workspace, engine) = create_workspace(&[
        ("src/key.txt", "TOKEN\n"),
        ("src/a,b.txt", "TOKEN\n"),
        ("src/other.txt", "plain\n"),
        ("secret/key.txt", "TOKEN\n"),
        ("secret/src/key.txt", "TOKEN\n"),
    ]);
    let each_key = ["secret/key.txt", "secret/src/key.txt", "src/key.txt"];
    let source = ["src/a,b.txt", "src/key.txt"];
    let cases: [(&[&str], &[&str]); 11] = [
        (&["src/other.txt"], &[]),
        (&["src/*other*"], &[]),
        (&["key.txt"], &[]),
        (&["**/key.txt"], &each_key),
        (&["*y.txt"], &each_key),
        (&["*y.{md,txt}"], &each_key),
        (&["./src"], &source),
        (
            &["src/a,*", "secret\\key.txt"],
            &["secret/key.txt", "src/a,b.txt"],
        ),
        (&["s[],r]c/{k,z}*", "src/a,b.txt"], &source),
        (&["src/", "s\\ecret/*.txt"], &source),
        (
            &["src/", "."],
            &[
                "secret/key.txt",
                "secret/src/key.txt",
                "src/a,b.txt",
                "src/key.txt",
            ],
        ),
    ];

    for (include, expected) in cases {
        let include: Vec<String> = include.iter().map(|path| (*path).to_owned()).collect();
        for mode in ["plain", "regex", "auto"] {
            let result = search(&engine, "TOKEN", mode, &include).unwrap();
            let mut paths = collect_paths(&result);
            paths.sort_unstable();
            assert_eq!(paths, expected, "{include:?} in the mode {mode}");
        }
    }
}

#[test]
fn outside_include_paths_return_absolute_matches() {
    let (_workspace, engine) = create_workspace(&[("app.py", "REP = 1\n")]);
    let outside = create_outside(&[
        ("solve.py", "REP\nc+=4\n"),
        ("musicxml/xmlToM21.py", "def function():\n    return 1\n"),
        ("musicxml/notes.txt", "function\n"),
    ]);
    let root = format_path(&outside);

    let file = search(
        &engine,
        r"REP|c\+=4",
        "regex",
        &[format!("{root}/solve.py")],
    )
    .unwrap();
    let folder = search(&engine, "function", "plain", &[format!("{root}/musicxml")]).unwrap();
    let glob = search(&engine, "function", "plain", &[format!("{root}/**/*.py")]).unwrap();

    let solve = format!("{root}/solve.py");
    let python = format!("{root}/musicxml/xmlToM21.py");
    assert_eq!(collect_paths(&file), [solve.as_str(), solve.as_str()]);
    assert_eq!(
        collect_paths(&folder),
        [format!("{root}/musicxml/notes.txt"), python.clone()]
    );
    assert_eq!(collect_paths(&glob), [python]);
    assert_eq!(folder.0[1].7, [(2, "    return 1".to_owned())]);
}

#[test]
fn mixed_include_paths_page_the_index_before_outside_files() {
    let (workspace, engine) = create_workspace(&[("cracker.py", "UNIGRAM_GAP = 1\n")]);
    let outside = create_outside(&[("cracker_template.py", "UNIGRAM_GAP = 2\n")]);
    let include = [
        format!("{}/cracker_template.py", format_path(&outside)),
        format!("{}/cracker.py", format_path(&workspace)),
    ];

    let all = search(&engine, "UNIGRAM_GAP", "auto", &include).unwrap();
    let first = search_page(&engine, &include, 0).unwrap();
    let second = search_page(&engine, &include, first.9.unwrap()).unwrap();

    let template = format!("{}/cracker_template.py", format_path(&outside));
    assert_eq!(collect_paths(&all), ["cracker.py", template.as_str()]);
    assert_eq!(collect_paths(&first), ["cracker.py"]);
    assert_eq!(collect_paths(&second), [template.as_str()]);
    assert_eq!(second.9, None);
}

#[test]
fn invalid_regular_expressions_tell_how_to_search_literal_text() {
    let (_workspace, engine) =
        create_workspace(&[("parse.py", "StreamingParseResult(normal_text=x)\n")]);
    let query = "StreamingParseResult(normal_text=";

    let regex = search(&engine, query, "regex", &[]);
    let auto = search(&engine, query, "auto", &[]).unwrap();
    let missing = search(
        &engine,
        query,
        "plain",
        &["/ovid-missing-folder/x.py".to_owned()],
    );

    let Err(FffError::Pattern(message)) = regex else {
        panic!("expected a pattern error");
    };
    assert_eq!(
        message,
        "The query is not a valid regular expression (unclosed group). Send mode \"plain\" to \
         search for the literal text, or escape the special characters with a backslash."
    );
    assert_eq!(
        (collect_paths(&auto), auto.1.as_str()),
        (vec!["parse.py"], "plain")
    );
    assert!(matches!(missing, Err(FffError::Path(message)) if message.contains("does not exist")));
}

#[test]
fn multi_grep_matches_outside_files_as_literal_text() {
    let (workspace, engine) = create_workspace(&[("cracker.py", "UNIGRAM_GAP = a+b\n")]);
    let outside = create_outside(&[("template.py", "aab\nUNIGRAM_GAP\nx = a+b\n")]);
    let template = format!("{}/template.py", format_path(&outside));
    let mut constraints = build_constraints();
    constraints.include = vec![
        template.clone(),
        format!("{}/cracker.py", format_path(&workspace)),
    ];

    let result = grep_multiple(
        &engine.inner,
        FffMultiGrepRequest {
            patterns: vec!["UNIGRAM_GAP".to_owned(), "a+b".to_owned()],
            constraints,
            smart_case: true,
            file_offset: 0,
            limit: 20,
            matches_per_file: 10,
            context_before: 0,
            context_after: 0,
            max_file_bytes: 1024,
            timeout_seconds: 5.0,
            classify_definitions: false,
        },
        Default::default(),
    )
    .unwrap();

    let lines: Vec<(&str, usize)> = result
        .0
        .iter()
        .map(|matched| (matched.0.as_str(), matched.1))
        .collect();
    assert_eq!(
        lines,
        [
            ("cracker.py", 1),
            (template.as_str(), 2),
            (template.as_str(), 3)
        ]
    );
}

fn search(
    engine: &NativeFffEngine,
    query: &str,
    mode: &str,
    include: &[String],
) -> Result<NativeFffGrepResult, FffError> {
    let mut request = build_request(query, include);
    request.mode = mode.to_owned();
    grep(&engine.inner, request, Default::default())
}

fn search_page(
    engine: &NativeFffEngine,
    include: &[String],
    file_offset: usize,
) -> Result<NativeFffGrepResult, FffError> {
    let mut request = build_request("UNIGRAM_GAP", include);
    request.file_offset = file_offset;
    request.limit = 1;
    grep(&engine.inner, request, Default::default())
}

fn build_request(query: &str, include: &[String]) -> FffGrepRequest {
    let mut constraints = build_constraints();
    constraints.include = include.to_vec();
    FffGrepRequest {
        query: query.to_owned(),
        constraints,
        mode: "plain".to_owned(),
        smart_case: true,
        file_offset: 0,
        limit: 20,
        matches_per_file: 10,
        context_before: 0,
        context_after: 1,
        max_file_bytes: 1024,
        timeout_seconds: 5.0,
        classify_definitions: false,
    }
}

fn collect_paths(result: &NativeFffGrepResult) -> Vec<&str> {
    result.0.iter().map(|matched| matched.0.as_str()).collect()
}
