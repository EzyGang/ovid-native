use crate::workspace::{DiffRowKind, FileDiff, compute_file_diff};

fn format_rows(diff: &FileDiff) -> Vec<String> {
    diff.rows
        .iter()
        .map(|row| {
            let sign = match row.kind {
                DiffRowKind::Removed => '-',
                DiffRowKind::Added => '+',
            };
            format!("{}{sign}{}", row.line, row.text)
        })
        .collect()
}

#[test]
fn a_diff_lists_only_the_changed_rows_of_each_place_with_their_line_numbers() {
    let before = "one\ntwo\nthree\nfour\nfive\nsix\nseven\n";
    let after = "zero\none\nTWO\n2\nthree\nfour\nsix\nSEVEN\n";

    let diff = compute_file_diff(before, after);

    assert_eq!(
        format_rows(&diff),
        [
            "1+zero", "2-two", "3+TWO", "4+2", "5-five", "7-seven", "8+SEVEN"
        ]
    );
    assert_eq!((diff.removed, diff.added), (3, 4));
    assert_eq!(compute_file_diff(before, before), FileDiff::default());
    assert_eq!(format_rows(&compute_file_diff("", "new\n")), ["1+new"]);
    assert_eq!(format_rows(&compute_file_diff("old\n", "")), ["1-old"]);
}

#[test]
fn a_diff_with_repeated_rows_rebuilds_the_new_text() {
    let before: Vec<_> = (0..60).map(|index| (index * 7 % 5).to_string()).collect();
    let after: Vec<_> = (0..70).map(|index| (index * 3 % 5).to_string()).collect();

    let diff = compute_file_diff(&before.join("\n"), &after.join("\n"));

    let mut rebuilt = before;
    let is_removed = |kind| kind == DiffRowKind::Removed;
    for row in diff.rows.iter().rev().filter(|row| is_removed(row.kind)) {
        assert_eq!(rebuilt.remove(row.line - 1), row.text);
    }
    for row in diff.rows.iter().filter(|row| !is_removed(row.kind)) {
        rebuilt.insert(row.line - 1, row.text.clone());
    }
    assert_eq!(rebuilt, after);
}

#[test]
fn a_diff_counts_the_rows_above_its_limits() {
    let build_text =
        |prefix: &str| -> String { (0..900).map(|index| format!("{prefix}{index}\n")).collect() };
    let rewritten = compute_file_diff(&build_text("old "), &build_text("new "));
    assert_eq!((rewritten.removed, rewritten.added), (900, 900));
    assert_eq!(rewritten.rows.len(), 200);
    assert_eq!(rewritten.rows[199].line, 200);

    let long = "x".repeat(16_384);
    let wide = compute_file_diff("short\n", &format!("{long}\nlast\n"));
    assert_eq!((wide.removed, wide.added), (1, 2));
    assert_eq!(format_rows(&wide), ["1-short"]);
}
