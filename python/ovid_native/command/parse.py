from ovid_core.tools.commands import FileRedirect, ShellWord

from ovid_native import _native
from ovid_native.command.errors import (
    CommandConfigurationError,
    CommandExecutionError,
    CommandParseLimitError,
    CommandSyntaxError,
)
from ovid_native.command.models import CompoundCommand, ParsedCommand, SimpleCommand
from ovid_native.execution import NativeErrorTranslator
from ovid_native.runtime import ensure_native_compatibility


_ERROR_TRANSLATOR = NativeErrorTranslator(
    {
        _native.NativeCommandConfigurationError: CommandConfigurationError,
        _native.NativeCommandExecutionError: CommandExecutionError,
        _native.NativeCommandSyntaxError: CommandSyntaxError,
        _native.NativeCommandParseLimitError: CommandParseLimitError,
    }
)


def parse_command(command: str) -> ParsedCommand:
    """Return what the embedded shell runs for `command`, without running it.

    The parser and its options are those of `WorkspaceCommandRequest` and of a job without a PTY.
    The call blocks its thread, so an async caller runs it in a worker thread.
    """
    ensure_native_compatibility()
    try:
        commands, compounds, rejected_texts = _native.parse_command_text(command)
    except _ERROR_TRANSLATOR.native_errors as error:
        raise _ERROR_TRANSLATOR(error) from error

    return ParsedCommand(
        commands=tuple(
            SimpleCommand(
                words=_convert_words(words),
                assignments=_convert_words(assignments),
                redirects=_convert_redirects(redirects),
                here_texts=_convert_words(here_texts),
            )
            for words, assignments, (redirects, here_texts) in commands
        ),
        compounds=tuple(
            CompoundCommand(kind=kind, redirects=_convert_redirects(redirects), here_texts=_convert_words(here_texts))
            for kind, (redirects, here_texts) in compounds
        ),
        rejected_texts=tuple(rejected_texts),
    )


def _convert_redirects(redirects: _native.NativeFileRedirects) -> tuple[FileRedirect, ...]:
    return tuple(
        FileRedirect(operator=operator, target=ShellWord(text=text, expansion=expansion))
        for operator, (text, expansion) in redirects
    )


def _convert_words(words: list[_native.NativeShellWord]) -> tuple[ShellWord, ...]:
    return tuple(ShellWord(text=text, expansion=expansion) for text, expansion in words)
