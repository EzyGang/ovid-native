use pyo3::prelude::*;

use crate::command::parse::{
    CompoundCommand, Expansion, ParsedCommand, Redirects, ShellWord, SimpleCommand, parse_command,
};
use crate::command::python::to_python_error;
use crate::python_boundary::native_tuples;

native_tuples! {
    ParsedCommand { commands, compounds, rejected_texts, shells }
    SimpleCommand { words, assignments, redirects, shell, is_piped }
    CompoundCommand { kind, redirects, assignments }
    Redirects { files, here_texts }
    ShellWord {
        text,
        expansion => match expansion {
            Expansion::None => "none",
            Expansion::Pattern => "pattern",
            Expansion::Value => "value",
            Expansion::Other => "other",
        },
    }
}

#[pyfunction]
pub(in crate::command) fn parse_command_text(
    py: Python<'_>,
    command: &str,
) -> PyResult<ParsedCommand> {
    py.detach(|| parse_command(command))
        .map_err(to_python_error)
}
