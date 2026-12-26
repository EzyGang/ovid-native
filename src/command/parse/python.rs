use pyo3::prelude::*;

use crate::command::parse::{Expansion, Redirects, ShellWord, parse_command};
use crate::command::python::to_python_error;

type NativeShellWord = (String, &'static str);
type NativeRedirects = (Vec<(&'static str, NativeShellWord)>, Vec<NativeShellWord>);
type NativeSimpleCommand = (Vec<NativeShellWord>, Vec<NativeShellWord>, NativeRedirects);
type NativeParsedCommand = (
    Vec<NativeSimpleCommand>,
    Vec<(&'static str, NativeRedirects)>,
    Vec<String>,
);

#[pyfunction]
pub(in crate::command) fn parse_command_text(
    py: Python<'_>,
    command: String,
) -> PyResult<NativeParsedCommand> {
    let parsed = py
        .detach(|| parse_command(&command))
        .map_err(to_python_error)?;
    let commands = parsed.commands.into_iter().map(|command| {
        (
            convert_words(command.words),
            convert_words(command.assignments),
            convert_redirects(command.redirects),
        )
    });
    let compounds = parsed
        .compounds
        .into_iter()
        .map(|compound| (compound.kind, convert_redirects(compound.redirects)));
    Ok((
        commands.collect(),
        compounds.collect(),
        parsed.rejected_texts,
    ))
}

fn convert_redirects(redirects: Redirects) -> NativeRedirects {
    let files = redirects.files.into_iter();
    (
        files
            .map(|(operator, target)| (operator, convert_word(target)))
            .collect(),
        convert_words(redirects.here_texts),
    )
}

fn convert_words(words: Vec<ShellWord>) -> Vec<NativeShellWord> {
    words.into_iter().map(convert_word).collect()
}

fn convert_word(word: ShellWord) -> NativeShellWord {
    let expansion = match word.expansion {
        Expansion::None => "none",
        Expansion::Pattern => "pattern",
        Expansion::Value => "value",
        Expansion::Other => "other",
    };
    (word.text, expansion)
}
