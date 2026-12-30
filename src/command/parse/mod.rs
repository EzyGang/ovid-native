mod braces;
mod nesting;
mod parameters;
mod program;
pub(super) mod python;
mod simple;
mod words;

use std::path::PathBuf;
use std::sync::LazyLock;

use brush_parser::ParserOptions;
use tokio::runtime::Builder;

use crate::command::CommandError;
use crate::command::launcher::ScopedLauncher;
use crate::command::parse::program::Reader;
use crate::command::shell::build_shell;
use crate::command::spawner::ScopedSpawner;
use crate::command::types::validate_input;

#[derive(Clone, Debug, Default, Eq, PartialEq)]
pub(crate) struct ParsedCommand {
    pub commands: Vec<SimpleCommand>,
    pub compounds: Vec<CompoundCommand>,
    pub rejected_texts: Vec<String>,
    /// The parent of each shell. The first entry is the shell of the text.
    pub shells: Vec<usize>,
}

#[derive(Clone, Debug, Default, Eq, PartialEq)]
pub(crate) struct SimpleCommand {
    pub words: Vec<ShellWord>,
    pub assignments: Vec<ShellWord>,
    pub redirects: Redirects,
    /// The place in `ParsedCommand::shells` of the shell that runs the command.
    pub shell: usize,
    pub is_piped: bool,
}

#[derive(Clone, Debug, Eq, PartialEq)]
pub(crate) struct CompoundCommand {
    pub kind: &'static str,
    pub redirects: Redirects,
    /// Each value of the variable of a `for` loop.
    pub assignments: Vec<ShellWord>,
}

#[derive(Clone, Debug, Default, Eq, PartialEq)]
pub(crate) struct Redirects {
    pub files: Vec<(&'static str, ShellWord)>,
    pub here_texts: Vec<ShellWord>,
}

/// A word after quote removal. When it has an expansion, the text keeps the source of the expansion,
/// and the shell can pass another text, no word, or many words.
#[derive(Clone, Debug, Default, Eq, PartialEq)]
pub(crate) struct ShellWord {
    pub text: String,
    pub expansion: Expansion,
}

/// What the shell expands in a word. A word with many expansions has the last kind in this order.
#[derive(Clone, Copy, Debug, Default, Eq, Ord, PartialEq, PartialOrd)]
pub(crate) enum Expansion {
    #[default]
    None,
    /// A glob, a tilde or braces.
    Pattern,
    /// The value of a parameter, a number, or the output of commands that the result lists.
    Value,
    /// An expansion that can run or change something that the result does not list, or a process
    /// substitution.
    Other,
}

/// Parses a command text with the parser and the parser options of the shell that runs commands.
/// Runs nothing.
pub(crate) fn parse_command(command: &str) -> Result<ParsedCommand, CommandError> {
    validate_input(command, &[], &[])?;
    // An execution request accepts a longer text. This limit bounds the time of a parse, because
    // nothing can stop a parse.
    if command.chars().count() > 131_072 {
        return Err(CommandError::ParseLimit(
            "command text is longer than 131072 characters".to_owned(),
        ));
    }

    // The parser recurses with the nesting of the text, and the stack of the caller can be small.
    std::thread::scope(|scope| {
        std::thread::Builder::new()
            .name("ovid-command-parse".to_owned())
            .stack_size(64 * 1_024 * 1_024)
            .spawn_scoped(scope, || read_command(command))
            .map_err(|error| CommandError::Execution(error.to_string()))?
            .join()
            .unwrap_or_else(|_| {
                Err(CommandError::Execution(
                    "command parser stopped unexpectedly".to_owned(),
                ))
            })
    })
}

/// The deepest nesting that one text can have. Each limit on recursion uses this value.
const MAX_NESTING: usize = 64;

/// The options of a shell that the runner builds, because `brush-core` changes some defaults.
static PARSER_OPTIONS: LazyLock<Result<ParserOptions, String>> = LazyLock::new(|| {
    let shell = build_shell(
        PathBuf::from("/"),
        ScopedLauncher::default(),
        ScopedSpawner::default(),
    );
    Builder::new_current_thread()
        .build()
        .map_err(|error| error.to_string())?
        .block_on(shell)
        .map(|shell| shell.parser_options())
        .map_err(|error| error.to_string())
});

fn read_command(command: &str) -> Result<ParsedCommand, CommandError> {
    let options = PARSER_OPTIONS
        .as_ref()
        .map_err(|error| CommandError::Execution(error.clone()))?;
    let mut reader = Reader::new(options);
    reader.read_text(command)?;
    Ok(reader.output)
}

fn build_nesting_error() -> CommandError {
    CommandError::ParseLimit("command text is nested too deeply".to_owned())
}
