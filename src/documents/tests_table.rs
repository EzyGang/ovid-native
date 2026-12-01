use std::fs;

use tempfile::tempdir;

use crate::documents::test_fixtures::{LIMITS, control, state, xlsx};
use crate::documents::{DocumentError, DocumentLimits, read_table};

fn strings(values: &[&str]) -> Vec<String> {
    values.iter().map(|value| (*value).to_owned()).collect()
}

#[test]
fn xlsx_sheet_returns_the_header_and_a_row_window() {
    let root = tempdir().expect("root");
    let rows: &[&[&str]] = &[
        &["name", "qty", "note"],
        &["apple", "3", "red"],
        &["pear", "5", "green"],
        &["fig", "7", "dry"],
    ];
    fs::write(root.path().join("stock.xlsx"), xlsx("Stock", rows)).expect("xlsx");
    let documents = state(
        root.path(),
        DocumentLimits {
            max_rows: 2,
            max_columns: 2,
            ..LIMITS
        },
    );

    let first = read_table(&documents, "stock.xlsx", None, 0, 10, &control()).expect("first");
    let named =
        read_table(&documents, "stock.xlsx", Some("Stock"), 2, 10, &control()).expect("named");
    let missing = read_table(&documents, "stock.xlsx", Some("Other"), 0, 10, &control());

    assert_eq!(
        (first.format, first.sheet.as_deref()),
        ("xlsx", Some("Stock"))
    );
    assert_eq!(first.sheets, strings(&["Stock"]));
    assert_eq!(first.header, strings(&["name", "qty"]));
    assert_eq!(
        first.rows,
        [strings(&["apple", "3"]), strings(&["pear", "5"])]
    );
    assert_eq!(
        (
            first.total_rows,
            first.total_columns,
            first.columns_truncated
        ),
        (3, 3, true)
    );
    assert_eq!(
        (named.offset, named.rows.clone()),
        (2, vec![strings(&["fig", "7"])])
    );
    assert_eq!(
        missing,
        Err(DocumentError::Format(
            "stock.xlsx has no sheet named Other".to_owned()
        ))
    );
}

#[test]
fn csv_files_decode_their_encoding_and_delimiter() {
    let root = tempdir().expect("root");
    fs::write(
        root.path().join("menu.csv"),
        b"dish,price\ncaf\xe9 cr\xe8me,4\nbr\xfbl\xe9e,6\n",
    )
    .expect("csv");
    fs::write(root.path().join("menu.tsv"), "dish\tprice\nsoup\t3\n").expect("tsv");
    let documents = state(root.path(), LIMITS);

    let latin = read_table(&documents, "menu.csv", None, 0, 10, &control()).expect("latin");
    let tabbed = read_table(&documents, "menu.tsv", None, 0, 10, &control()).expect("tsv");

    assert_eq!(
        (latin.format, latin.encoding),
        ("csv", Some("windows-1252"))
    );
    assert_eq!(latin.header, strings(&["dish", "price"]));
    assert_eq!(
        latin.rows,
        [strings(&["café crème", "4"]), strings(&["brûlée", "6"])]
    );
    assert_eq!((latin.total_rows, latin.columns_truncated), (2, false));
    assert_eq!(tabbed.rows, [strings(&["soup", "3"])]);
}

#[test]
fn read_table_rejects_other_formats_and_damaged_workbooks() {
    let root = tempdir().expect("root");
    fs::write(root.path().join("notes.txt"), b"text").expect("text");
    let mut damaged = xlsx("Sheet", &[&["a"]]);
    let sheet = damaged
        .windows(4)
        .rposition(|window| window == b"PK\x03\x04")
        .expect("entry");
    damaged.truncate(sheet + 40);
    fs::write(root.path().join("damaged.xlsx"), damaged).expect("damaged");
    let documents = state(root.path(), LIMITS);

    assert_eq!(
        read_table(&documents, "notes.txt", None, 0, 10, &control()),
        Err(DocumentError::Format(
            "notes.txt is a text file, and read_table supports only XLSX, XLS, ODS and CSV"
                .to_owned()
        ))
    );
    assert!(matches!(
        read_table(&documents, "damaged.xlsx", None, 0, 10, &control()),
        Err(DocumentError::Format(_))
    ));
}
