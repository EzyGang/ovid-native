use std::time::{Duration, Instant};

use ovid_native_core::Workspace;
use tempfile::TempDir;

use super::build_request;
use crate::command::execute;
use crate::command::runtime::spawn_thread;

const DEEP: &str = "recursion too deep";
const NESTED: &str = "nested too deeply";
const ARITHMETIC: &str = "expression recursion level exceeded";

/// Commands that recurse without an end.
const ENDLESS: &[(&str, &str)] = &[
    ("f() { f; }; f", "f: recursion too deep"),
    ("cd() { cd \"$@\"; }; cd /", "cd: recursion too deep"),
    ("a() { b; }; b() { a; }; a", DEEP),
    ("f() { command eval f; }; f", DEEP),
    ("f() { builtin eval f; }; f", DEEP),
    ("f() { { ( f ); }; }; f", DEEP),
    ("f() { ! f; }; f", DEEP),
    // The function or the arithmetic in its argument can reach the end of the stack first.
    ("f() { f \"$1${a:-$((1 + 2))}\"; }; f a", "recursion"),
    (
        "f() { if while until f; do :; done; do :; done; then :; fi; }; f",
        DEEP,
    ),
    (
        "f() { for i in 1; do for ((;;)); do case x in x) f;; esac; done; done; }; f",
        DEEP,
    ),
    ("f() { [[ a == a ]] && f; }; set -x; f", DEEP),
    ("f() { f <<< x > /dev/null; }; f", DEEP),
    ("f() { return 1; }; trap 'g' ERR; g() { g; }; f", DEEP),
    ("trap 'g' RETURN; g() { g; }; g", DEEP),
    ("trap 'g' DEBUG; g() { g; }; :", DEEP),
    ("set -T; trap 'g' DEBUG; g() { g; }; :", DEEP),
    ("trap 'f' USR1; f() { f; }; eval f", DEEP),
    ("x='eval \"$x\"'; eval \"$x\"", DEEP),
    ("echo '. ./s.sh' > s.sh; . ./s.sh", DEEP),
    (
        "echo 'source ./t.sh a' > t.sh; f() { source ./t.sh; }; f",
        DEEP,
    ),
    // The shell does not pass on what a completion function writes.
    ("f() { compgen -F f x; }; f", ""),
    ("x='${x@P}'; echo ${x@P}", DEEP),
    ("x=x; echo $((x))", ARITHMETIC),
    ("x=y; y=x; ((x))", ARITHMETIC),
    ("x=x; let x", ARITHMETIC),
    ("x='x + 1'; [[ x -eq 1 ]]", ARITHMETIC),
    ("a[0]='a[a[0]]'; echo $((a[0]))", ARITHMETIC),
    ("a[0]='a[0]'; echo ${a[a[0]]}", ARITHMETIC),
    ("x=x; y=abc; echo ${y:x}", ARITHMETIC),
    ("x=x; for ((i = x;;)); do :; done", ARITHMETIC),
    ("x=x; echo <<< $((x))", ARITHMETIC),
    ("x=x; printf -v 'a[x]' 1", ARITHMETIC),
    (
        "FUNCNEST=5; f() { f; }; f",
        "f: maximum function nesting level exceeded (5)",
    ),
];

/// Texts that nest `(before, after)` around a middle part.
const NESTINGS: &[(&str, (&str, &str), &str, &str)] = &[
    ("", ("{ ", "; }"), ":", NESTED),
    ("", ("( ", " )"), ":", NESTED),
    ("", ("if :; then ", "; fi"), ":", NESTED),
    ("", ("if :; then :; else ", "; fi"), ":", NESTED),
    ("", ("while :; do ", "; done"), "break", NESTED),
    ("", ("for i in a; do ", "; done"), ":", NESTED),
    ("", ("for ((;;)); do ", "; done"), "break", NESTED),
    ("", ("case a in a) ", ";; esac"), ":", NESTED),
    ("", ("f() { ", "; }"), ":", NESTED),
    ("", ("coproc ", ""), ":", NESTED),
    ("", (": <( ", " )"), ":", NESTED),
    ("[[ ", ("( ", " )"), "a == a", NESTED),
    ("[[ ", ("! ", ""), "a == a", NESTED),
    ("[[ ", ("a == b || ", ""), "a == a", NESTED),
    ("test ", ("! ", ""), "a", ""),
    ("test ", ("\\( ", " \\)"), "a", ""),
    ("test ", ("a -a ", ""), "a", ""),
    ("echo ", ("{a,", "}"), "b", NESTED),
    ("echo ", ("$(", ")"), "echo", NESTED),
    ("echo ", ("${a:-", "}"), "b", NESTED),
    ("echo ", ("\"${a:-", "}\""), "b", NESTED),
    ("echo ", ("`", "`"), "b", ""),
    ("echo $((", ("(", ")"), "1", ""),
    ("echo $((", ("-", ""), " 1", ""),
    ("echo $((", ("! ", ""), "1", ""),
    ("echo $((", ("1 ? ", " : 0"), "1", ""),
    ("echo $((", ("0 ? 0 : ", ""), "1", ""),
    ("echo $((", ("a = ", ""), "1", ""),
    ("echo $((", ("1 ** ", ""), "1", ""),
    ("echo $((", ("1 + ", ""), "1", ""),
    ("echo $((", ("1 || ", ""), "1", ""),
    ("echo $((", ("a[", "]"), "0", ""),
    ("echo ${", ("a[", "]"), "0", ""),
    ("unset ", ("a[", "]"), "0", ""),
    ("printf -v ", ("a[", "]"), "0", ""),
    ("declare ", ("a[", "]=1"), "0", ""),
    ("read -r <<< x ", ("a[", "]"), "0", ""),
    ("", ("a[", "]=1"), "0", ""),
    ("shopt -s extglob; [[ a == ", ("@(", ")"), "a", ""),
    ("shopt -s extglob; echo ", ("@(", ")"), "a", ""),
    ("shopt -s extglob; echo ${a#", ("@(", ")"), "a", ""),
    ("shopt -s extglob; case a in ", ("@(", ")"), "a", ""),
    ("[[ a =~ ", ("(", ")"), "a", ""),
    (": << E\n", ("$((", "))"), "1", ""),
];

/// Runs `commands` one after another in this process, and lists those that did not end with the
/// expected text.
fn list_failures(commands: impl Iterator<Item = (String, &'static str)>) -> Vec<String> {
    let temporary = TempDir::new().expect("temporary directory should exist");
    let root = temporary.path().to_str().expect("path should be UTF-8");
    let workspace = Workspace::new(root, None).expect("workspace should exist");

    let mut failures = Vec::new();
    for (command, expected) in commands {
        let mut request = build_request(&command);
        request.timeout = Duration::from_secs(60);
        let result = execute(&workspace, request).expect("command should run");
        if result.timed_out || !result.tail.contains(expected) {
            let command: String = command.chars().take(80).collect();
            let start: String = result.tail.chars().take(200).collect();
            failures.push(format!("{command}: {:?} {start}", result.exit_code));
        }
    }
    let next = execute(&workspace, build_request("echo next")).expect("next command should run");
    assert_eq!(next.tail, "next\n");
    failures
}

#[test]
fn endless_recursion_ends_with_an_error() {
    let commands = ENDLESS
        .iter()
        .map(|(command, expected)| ((*command).to_owned(), *expected));

    assert_eq!(list_failures(commands), Vec::<String>::new());
}

#[test]
fn deep_nesting_does_not_stop_the_process() {
    let commands = NESTINGS
        .iter()
        .flat_map(|(start, (before, after), middle, expected)| {
            let end = match *start {
                "[[ " | "[[ a =~ " | "shopt -s extglob; [[ a == " => " ]]",
                "echo $((" => "))",
                "echo ${" | "shopt -s extglob; echo ${a#" => "}",
                "shopt -s extglob; case a in " => ") :;; esac",
                _ => "",
            };
            [5_000, 50_000].map(|depth| {
                let (before, after) = (before.repeat(depth), after.repeat(depth));
                (format!("{start}{before}{middle}{after}{end}"), *expected)
            })
        });

    assert_eq!(list_failures(commands), Vec::<String>::new());
}

#[test]
fn recursion_that_ends_can_be_deep() {
    let commands = [
        (
            "f() { if [ $1 -gt 0 ]; then f $(($1 - 1)); else echo end; fi; }; f 1000",
            "end\n",
        ),
        (
            "f() { for i in 1; do while :; do case x in x) if (($1)); then f $(($1 - 1)); \
             else echo end; fi;; esac; break; done; done; }; f 400",
            "end\n",
        ),
        (
            "f() { (($1)) || { echo end; return; }; ( f $(($1 - 1)) ); }; f 200",
            "end\n",
        ),
    ];

    let commands = commands.map(|(command, expected)| (command.to_owned(), expected));
    assert_eq!(list_failures(commands.into_iter()), Vec::<String>::new());
}

#[test]
fn recursion_that_never_waits_can_be_stopped() {
    let temporary = TempDir::new().expect("temporary directory should exist");
    let root = temporary.path().to_str().expect("path should be UTF-8");
    let workspace = Workspace::new(root, None).expect("workspace should exist");
    let mut request = build_request("f() { (f); (f); }; f 2> /dev/null");
    request.timeout = Duration::from_secs(1);
    let started = Instant::now();

    let result = execute(&workspace, request).expect("command should run");

    assert!(result.timed_out);
    assert!(started.elapsed() < Duration::from_secs(5));
}

#[test]
fn stack_that_the_system_refuses_is_an_error() {
    let builder = std::thread::Builder::new().stack_size(1 << 50);

    let error = spawn_thread(builder, || ()).expect_err("no system has this address space");

    assert!(error.to_string().contains("cannot start a thread"));
}
