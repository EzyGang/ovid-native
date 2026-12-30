use crate::{LineEnding, NormalizedText};

const MIXED: &str = "\u{feff}one\ntwo\r\nthrée\rfour\r\nfive";

#[test]
fn mixed_line_endings_return_to_the_disk_as_they_were() {
    let text = NormalizedText::decode(MIXED.as_bytes().to_vec()).expect("text");

    assert_eq!(text.source, "one\ntwo\nthrée\nfour\nfive");
    assert_eq!(text.serialize(), MIXED.as_bytes());
    assert_eq!(
        text.mixed_line_endings(),
        [
            LineEnding::Lf,
            LineEnding::CrLf,
            LineEnding::Cr,
            LineEnding::CrLf
        ]
    );
    for uniform in ["a\nb\n", "a\r\nb\r\n", "a\rb\r", "a", ""] {
        let text = NormalizedText::decode(uniform.as_bytes().to_vec()).expect("text");
        assert!(text.mixed_line_endings().is_empty(), "{uniform:?}");
        assert_eq!(text.serialize(), uniform.as_bytes());
    }
}

#[test]
fn serialized_line_bounds_find_each_line_on_the_disk() {
    for source in [MIXED, "one\r\ntwo\r\nthrée\r\n", "one\rtwo\rthrée"] {
        let text = NormalizedText::decode(source.as_bytes().to_vec()).expect("text");
        for number in 1..=text.count_lines() {
            let bounds = text.get_serialized_line_bounds(number).expect("bounds");
            assert_eq!(Some(&source[bounds]), text.get_line(number), "{source:?}");
        }
        assert_eq!(text.get_serialized_line_bounds(0), None);
    }
}
