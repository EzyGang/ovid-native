use std::fs;

use tempfile::tempdir;

use crate::documents::extract::ExtractedUnit;
use crate::documents::test_fixtures::{LIMITS, archive, control, docx, paragraph, pdf, state};
use crate::documents::{DocumentError, DocumentFormat, DocumentLimits, extract};

#[test]
fn pdf_pages_become_markdown_pages_in_a_bounded_window() {
    let root = tempdir().expect("root");
    fs::write(
        root.path().join("report.pdf"),
        pdf(&["Alpha page", "Beta page", "Gamma page"]),
    )
    .expect("pdf");
    let documents = state(
        root.path(),
        DocumentLimits {
            max_pages: 2,
            ..LIMITS
        },
    );

    let first = extract(&documents, "report.pdf", 0, 10, u64::MAX, &control()).expect("first");
    let last = extract(&documents, "report.pdf", 2, 10, 0, &control()).expect("last");
    let past = extract(&documents, "report.pdf", 5, 10, 0, &control()).expect("past");

    assert_eq!((first.format, first.total_units), (DocumentFormat::Pdf, 3));
    assert_eq!(
        first
            .units
            .iter()
            .map(|unit| unit.number)
            .collect::<Vec<_>>(),
        [1, 2]
    );
    assert!(first.units[0].markdown.contains("Alpha page"));
    assert!(first.units[1].markdown.contains("Beta page"));
    assert_eq!(
        first.data.as_deref().map(<[u8]>::len),
        Some(first.size as usize)
    );
    assert_eq!(last.units.len(), 1);
    assert!(last.units[0].markdown.contains("Gamma page"));
    assert_eq!(last.data, None);
    assert!(past.units.is_empty());
}

#[test]
fn docx_headings_paragraphs_and_tables_keep_document_order() {
    let root = tempdir().expect("root");
    let table = "<w:tbl><w:tr><w:tc><w:p><w:r><w:t>Name</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r>\
                 <w:t>Value</w:t></w:r></w:p></w:tc></w:tr><w:tr><w:tc><w:p><w:r><w:t>a|b</w:t>\
                 </w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>1</w:t></w:r></w:p></w:tc></w:tr></w:tbl>";
    let body = [
        paragraph(None, "Preface &amp; scope&#33;"),
        paragraph(Some("Heading1"), "Overview"),
        paragraph(None, "First paragraph"),
        table.to_owned(),
        paragraph(Some("Heading2"), "Details"),
        "<w:p><w:r><w:t>Tab</w:t><w:tab/><w:t>bed</w:t></w:r></w:p>".to_owned(),
        paragraph(Some("Normal"), ""),
    ]
    .concat();
    fs::write(root.path().join("guide.docx"), docx(&body)).expect("docx");
    let documents = state(root.path(), LIMITS);

    let extraction = extract(&documents, "guide.docx", 0, 10, 0, &control()).expect("docx");

    assert_eq!(
        (extraction.format, extraction.total_units),
        (DocumentFormat::Docx, 3)
    );
    assert_eq!(
        extraction.units,
        [
            ExtractedUnit { number: 1, title: None, markdown: "Preface & scope!".to_owned() },
            ExtractedUnit {
                number: 2,
                title: Some("Overview".to_owned()),
                markdown: "# Overview\n\nFirst paragraph\n\n| Name | Value |\n| --- | --- |\n| a\\|b | 1 |"
                    .to_owned(),
            },
            ExtractedUnit {
                number: 3,
                title: Some("Details".to_owned()),
                markdown: "## Details\n\nTab\tbed".to_owned(),
            },
        ]
    );
}

#[test]
fn docx_decompression_cap_rejects_a_zip_bomb() {
    let root = tempdir().expect("root");
    let body = paragraph(None, &" ".repeat(4 * 1024 * 1024));
    fs::write(root.path().join("bomb.docx"), docx(&body)).expect("bomb");
    let documents = state(
        root.path(),
        DocumentLimits {
            max_decompressed_bytes: 1024 * 1024,
            ..LIMITS
        },
    );

    let result = extract(&documents, "bomb.docx", 0, 10, 0, &control());

    assert!(
        fs::metadata(root.path().join("bomb.docx"))
            .expect("size")
            .len()
            < 64 * 1024
    );
    assert_eq!(
        result,
        Err(DocumentError::Limit(
            "bomb.docx expands beyond the max_decompressed_bytes limit of 1048576 bytes".to_owned()
        ))
    );
}

#[test]
fn extract_rejects_unsupported_formats_and_damaged_documents() {
    let root = tempdir().expect("root");
    fs::write(root.path().join("notes.txt"), b"text").expect("text");
    fs::write(root.path().join("broken.pdf"), b"%PDF-1.4\nbroken").expect("pdf");
    fs::write(
        root.path().join("empty.docx"),
        archive(&[("word/document.xml", b"<w:document")]),
    )
    .expect("docx");
    let mut stored = archive(&[("word/document.xml", b"<w:document/>")]);
    for signature in [&b"PK\x03\x04"[..], &b"PK\x01\x02"[..]] {
        let offset = stored
            .windows(4)
            .position(|window| window == signature)
            .expect("header");
        let method = offset + if signature[2] == 3 { 8 } else { 10 };
        stored[method..method + 2].copy_from_slice(&12_u16.to_le_bytes());
    }
    fs::write(root.path().join("bzip2.docx"), stored).expect("bzip2");
    let documents = state(root.path(), LIMITS);
    let format_error = |path: &str| match extract(&documents, path, 0, 1, 0, &control()) {
        Err(DocumentError::Format(message)) => message,
        other => panic!("unexpected result for {path}: {other:?}"),
    };

    assert_eq!(
        format_error("notes.txt"),
        "notes.txt is a text file, and extract supports only PDF and DOCX"
    );
    assert_eq!(
        format_error("broken.pdf"),
        "broken.pdf is not a readable PDF"
    );
    assert_eq!(
        format_error("empty.docx"),
        "empty.docx has malformed document XML"
    );
    assert_eq!(
        format_error("bzip2.docx"),
        "bzip2.docx entry word/document.xml uses the unsupported compression method Bzip2"
    );
}
