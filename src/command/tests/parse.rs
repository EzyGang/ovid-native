use super::{build_request, create_workspace};
use crate::command::parse::{Expansion, ShellWord, parse_command};
use crate::command::{CommandError, execute};

#[test]
fn known_words_are_the_arguments_that_the_shell_passes() {
    let (_temporary, workspace) = create_workspace();

    for arguments in [
        r"$'\'' $'\x41\101\u00e9\t' $'a\0b' $'\ca'",
        r#""a\$b\c\"" a\ b 'c\d' $"x" """#,
        "a\\\nb \"c\\\nd\" 'e\\\nf'",
        "a#b {} {a} [ a[ = c=d !",
        "a\r b\u{b}c d\u{a0}e # f",
        "$ \"$\" a$ '*' \\* \"~\" a~ \"{a,b}\"",
    ] {
        let command = format!("printf '[%s]' {arguments}");
        let parsed = parse_command(&command).expect("text should parse");
        let result = execute(&workspace, build_request(&command)).expect("command should run");

        let [printf] = parsed.commands.as_slice() else {
            panic!("{arguments:?} should have one command");
        };
        let words = &printf.words[2..];
        let passed: String = words
            .iter()
            .map(|word| format!("[{}]", word.text))
            .collect();
        assert_eq!(passed, result.tail, "{arguments:?}");
        assert!(words.iter().all(ShellWord::is_known), "{arguments:?}");
    }
}

#[test]
fn words_with_an_expansion_or_a_glob_are_not_known() {
    let parsed = parse_command("$a \"$(b)\" `c` $((1)) ~ *.x [a-z] !(x) {d,e}f {1..2} {,g} z=~")
        .expect("text should parse");

    let words = format_words(&parsed.commands[0].words);
    assert_eq!(
        words,
        "?$a ?$(b) ?`c` ?$((1)) ?~ ?*.x ?[a-z] ?!(x) ?df ?ef ?1 ?2 ?g ?z=~"
    );
}

#[test]
fn a_word_has_the_kind_of_its_least_predictable_expansion() {
    for (expansion, words) in [
        (Expansion::Pattern, "*.x a[bc] ~/a {a,b} a?\"b\" A=~/x"),
        (
            Expansion::Value,
            "$a \"${a}/b\" ~/$a *$a {$a,$b} ${#a} ${a:-$(b)} ${a%.*} ${a:1:$b} ${a@Q} \"$@\" $((a + 1)) $(b) `b`",
        ),
        (
            Expansion::Other,
            "${a@P} ${!a} ${!a*} ${a[0]} ${a:=b} ${a:-${!b}} ${a:b[1]} $((a[1])) $((a = 1)) $((a++)) $(($(b))) $(|) \"$a$(|)\" <(b) A=(b)",
        ),
    ] {
        let command = format!("export {words}");
        let parsed = parse_command(&command).expect("text should parse");
        for word in &parsed.commands[0].words[1..] {
            assert_eq!(word.expansion, expansion, "{:?}", word.text);
        }
    }
}

#[test]
fn every_command_that_the_text_can_run_is_listed_in_source_order() {
    for (text, expected) in [
        (r"a $'\''; b; c $'\''", "a '; b; c '"),
        ("a #b\nc#d; e", "a; c#d; e"),
        ("a | b |& c && ! d || time e & f", "a; b; c; d; e; f"),
        ("(a); { b; }; a() { c; } > f", "a; b; c"),
        ("if a; then b; elif c; then d; else e; fi", "a; b; c; d; e"),
        ("while a; do b; done; until c; do d; done", "a; b; c; d"),
        ("for i in $(a) {b,$(c)}; do d; done", "a; c; d"),
        ("for ((i=$(a);;)); do b; done; (($(c)))", "a; b; c"),
        ("case $(a) in $(b)) c;& d) e;; esac", "a; b; c; e"),
        (
            "coproc X { a; }; [[ $(b) == $(c) && ! -f $(d) ]]",
            "a; b; c; d",
        ),
        ("a <<X; b\n$(c)`d`\nX\ne", "a; c; d; b; e"),
        ("a <<'X'\n$(b)\nX\nc", "a; c"),
        (
            "a \"$(b \"$(c ')'; d)\")\" `e \\`f\\``",
            "a ?$(b \"$(c ')'; d)\") ?`e \\`f\\``; b ?$(c ')'; d); c ); d; e ?`f`; f",
        ),
        ("a <(b) > >(c) < $(d)", "a ?<(( b )); b; c; d"),
        ("x=$(a) y=($(b)) z[$(c)]=1 z['$(d)']=1", "; a; b; c; d"),
        (
            "a ${x:-$(b)}\"${x:-'$(c)'}\"${x[$(d)]}${x:$(e)}${x/$(f)/$(g)}${x#`h`}$(($(i)))",
            "a ?${x:-$(b)}${x:-'$(c)'}${x[$(d)]}${x:$(e)}${x/$(f)/$(g)}${x#`h`}$(($(i))); b; c; d; e; f; g; h; i",
        ),
        ("a !(b; c)", "a ?!(b; c)"),
    ] {
        let parsed = parse_command(text).expect("text should parse");
        let commands: Vec<String> = parsed
            .commands
            .iter()
            .map(|command| format_words(&command.words))
            .collect();
        assert_eq!(commands.join("; "), expected, "{text:?}");
    }
}

#[test]
fn each_command_names_the_shell_that_runs_it_and_whether_a_pipe_gives_its_input() {
    for (text, expected, shells) in [
        ("a; { b; } && c", "a0 b0 c0", vec![0]),
        ("a; (b; (c)); d", "a0 b1 c2 d0", vec![0, 0, 1]),
        ("a & b", "a1 b0", vec![0, 0]),
        (
            "a | b | while c; do d; done; e",
            "a1 |b2 |c3 |d3 e0",
            vec![0, 0, 0, 0],
        ),
        ("a $(b) <(c); d", "a0 b1 c2 d0", vec![0, 0, 0]),
        ("coproc x { a; }; b", "a1 b0", vec![0, 0]),
    ] {
        let parsed = parse_command(text).expect("text should parse");
        let commands: Vec<String> = parsed
            .commands
            .iter()
            .map(|command| {
                let pipe = if command.is_piped { "|" } else { "" };
                format!("{pipe}{}{}", command.words[0].text, command.shell)
            })
            .collect();
        assert_eq!(
            (commands.join(" ").as_str(), parsed.shells),
            (expected, shells),
            "{text:?}"
        );
    }
}

#[test]
fn a_loop_lists_each_value_of_its_variable() {
    let parsed = parse_command("for x in a {b,c} *.d $e; do f; done; for x; do g; done")
        .expect("text should parse");
    let values: Vec<String> = parsed
        .compounds
        .iter()
        .map(|compound| format_words(&compound.assignments))
        .collect();

    assert_eq!(values, ["x=a ?x=b ?x=c ?x=*.d ?x=$e", "?x=$@"]);
}

#[test]
fn a_substitution_that_the_parser_rejects_does_not_hide_the_other_commands() {
    let parsed = parse_command("a $(b | | c); d").expect("text should parse");

    assert_eq!(parsed.commands.len(), 2);
    assert_eq!(parsed.rejected_texts, ["b | | c"]);
}

#[test]
fn a_text_without_a_safe_parse_gives_a_typed_error() {
    for text in ["a 'b", "a $(b", "a;;b", "if a; fi"] {
        assert!(
            matches!(parse_command(text), Err(CommandError::Syntax(_))),
            "{text:?}"
        );
    }
    for text in [
        "( ".repeat(1_000),
        "{ ".repeat(1_000),
        "case x in x) ".repeat(20),
        "coproc ".repeat(1_000),
        format!("[[ a{} ]]", " && a".repeat(1_000)),
        "a[`".repeat(32),
        format!("a <<X\n{}\nX", "${a:-".repeat(1_000)),
        format!("$(({}", "(".repeat(1_000)) + &")".repeat(1_002),
        "{".repeat(1_000),
        "{a,b}".repeat(20),
        "a".repeat(131_073),
    ] {
        assert!(
            matches!(parse_command(&text), Err(CommandError::ParseLimit(_))),
            "{:?}",
            &text[..20]
        );
    }
}

fn format_words(words: &[ShellWord]) -> String {
    let words: Vec<String> = words
        .iter()
        .map(|word| format!("{}{}", if word.is_known() { "" } else { "?" }, word.text))
        .collect();
    words.join(" ")
}
