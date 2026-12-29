use std::fs;
use std::ops::ControlFlow;
use std::path::Path;

use ovid_native_core::{
    MetadataLevel, ScanFileKind, ScanOrder, ScanRequest, WorkCompletion, WorkControl, Workspace,
};

use crate::search::SearchError;
use crate::search::grep::{SearchPage, grep, grep_files};
use crate::search::grep_file::search_entry;
use crate::search::grep_matcher::{build_searcher, compile_pattern};
use crate::search::tests::build_grep_request;
use crate::search::types::{GrepRequest, GrepResult};

const NAMES: [&str; 7] = ["a", "a.rs", "a-b", "b.txt", "B", "z", "z.rs"];
const LINES: [&str; 4] = ["needle", "other", "needle and needle", "need"];

struct Rng(u64);

#[test]
fn streamed_grep_equals_sequential_grep_for_random_fixtures() {
    for seed in 0..100 {
        let mut rng = Rng(seed);
        let root = tempfile::tempdir().expect("workspace");
        let mut files = Vec::new();
        populate(&mut rng, root.path(), "", 0, &mut files);
        if !files.is_empty() && link(&root.path().join(&files[0]), &root.path().join("link.rs")) {
            files.extend(vec!["link.rs".to_owned(); 2]);
        }
        let workspace = Workspace::new(&root.path().to_string_lossy(), None).expect("workspace");
        for _ in 0..4 {
            let request = build_random_request(&mut rng, &files);

            let streamed = grep(&workspace, &request);
            let sequential = grep_sequentially(&workspace, &request);
            assert_eq!(
                format!("{streamed:?}"),
                format!("{sequential:?}"),
                "seed {seed}: {:?} {:?}",
                request.paths,
                (
                    request.file_offset,
                    request.file_limit,
                    request.max_scan_files
                )
            );
        }
    }
}

#[test]
fn grep_files_searches_a_large_file_outside_the_workspace_under_its_label() {
    let folder = tempfile::tempdir().expect("folder");
    let path = folder.path().join("output.txt");
    let content = (0..500_000)
        .map(|index| format!("line {index:07}\n"))
        .collect::<String>();
    fs::write(&path, content).expect("file");
    let label = "artifact://0123456789abcdef".to_owned();
    let mut request = build_grep_request("line 0250000");
    request.max_file_bytes = 1 << 30;

    let result = grep_files(&[(path.clone(), label.clone())], &request).expect("grep");
    let missing = grep_files(&[(folder.path().join("missing.txt"), label)], &request);

    assert_eq!(result.files.len(), 1);
    let file = &result.files[0];
    assert_eq!(file.path, "artifact://0123456789abcdef");
    assert_eq!(file.matches[0].range.start.line, 250_001);
    assert!(file.coverage.complete, "the whole file should be searched");
    assert!(
        matches!(&missing, Err(SearchError::Read(message)) if message.starts_with("cannot read artifact://0123456789abcdef")),
        "{missing:?}"
    );
}

fn grep_sequentially(
    workspace: &Workspace,
    request: &GrepRequest,
) -> Result<GrepResult, SearchError> {
    let compiled = compile_pattern(request)?;
    let control = WorkControl::new(request.cancellation.clone(), None);
    let mut searcher = build_searcher(request);
    let mut page = SearchPage::default();
    let mut stopped = Ok(None);
    let scan = ScanRequest {
        selections: request.paths.clone(),
        include_hidden: request.include_hidden,
        respect_gitignore: request.respect_gitignore,
        exclude_directories: request.exclude_directories.clone(),
        file_kind: ScanFileKind::Files,
        metadata: MetadataLevel::Minimal,
        order: ScanOrder::Path,
        max_files: request.max_scan_files,
    };
    let walked = workspace.scan_each(&scan, &control, |entry| {
        let outcome = search_entry(&entry, request, &compiled.matcher, &mut searcher, &control);
        stopped = page.apply(outcome, request);
        match stopped {
            Ok(None) => ControlFlow::Continue(()),
            Ok(Some(_)) | Err(_) => ControlFlow::Break(()),
        }
    })?;
    let completion = match (stopped?, walked) {
        (Some(completion), _) => completion,
        (None, ControlFlow::Continue(summary)) => summary.completion,
        (None, ControlFlow::Break(())) => WorkCompletion::Complete,
    };

    Ok(page.finish(request, &compiled, completion))
}

fn build_random_request(rng: &mut Rng, files: &[String]) -> GrepRequest {
    let mut request =
        build_grep_request(["needle", "needle", "need(?=le)", "o.h"][rng.next_below(4)]);
    request.paths = vec![[".", ".", "**/*.rs", "**/*.txt"][rng.next_below(4)].to_owned()];
    if !files.is_empty() && rng.next_below(2) == 0 {
        request
            .paths
            .push(files[rng.next_below(files.len())].clone());
    }
    request.file_offset = rng.next_below(3);
    request.file_limit = 1 + rng.next_below(3);
    request.matches_per_file = 1 + rng.next_below(3);
    request.max_grep_matches = 1 + rng.next_below(8);
    request.max_scan_files =
        [1 + rng.next_below(3), 1 + rng.next_below(files.len() + 3)][rng.next_below(2)];
    request.max_file_bytes = [8, 4096][rng.next_below(2)];
    request.large_file_mode = ["skip", "prefix"][rng.next_below(2)].to_owned();
    request.context_before = rng.next_below(2);
    request
}

fn populate(rng: &mut Rng, root: &Path, prefix: &str, depth: usize, files: &mut Vec<String>) {
    for name in NAMES {
        if rng.next_below(3) != 0 {
            continue;
        }
        let relative = match prefix {
            "" => name.to_owned(),
            _ => format!("{prefix}/{name}"),
        };
        if depth < 3 && rng.next_below(2) == 0 {
            fs::create_dir(root.join(&relative)).expect("directory");
            populate(rng, root, &relative, depth + 1, files);
            continue;
        }
        let mut content = (0..rng.next_below(4))
            .map(|_| LINES[rng.next_below(LINES.len())])
            .collect::<Vec<_>>()
            .join("\n");
        if rng.next_below(10) == 0 {
            content.push('\0');
        }
        fs::write(root.join(&relative), content).expect("file");
        files.push(relative);
    }
}

#[cfg(unix)]
fn link(target: &Path, path: &Path) -> bool {
    std::os::unix::fs::symlink(target, path).expect("symbolic link");
    true
}

#[cfg(not(unix))]
fn link(_target: &Path, _path: &Path) -> bool {
    false
}

impl Rng {
    fn next_below(&mut self, bound: usize) -> usize {
        self.0 = self.0.wrapping_add(0x9E37_79B9_7F4A_7C15);
        let mut value = self.0;
        value = (value ^ (value >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
        value = (value ^ (value >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
        usize::try_from((value ^ (value >> 31)) % bound as u64).expect("bound fits usize")
    }
}
