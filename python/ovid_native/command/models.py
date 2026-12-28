import shlex
from typing import Literal, Self

from ovid_core.models import BaseModel
from pydantic import Field, model_validator

from ovid_native.command._programs import get_program


class WorkspaceCommandRequest(BaseModel):
    command: str = Field(min_length=1, max_length=4_194_304)
    cwd: str | None = Field(default=None, min_length=1, max_length=4_096)
    env: dict[str, str] = Field(default_factory=dict)
    env_remove: tuple[str, ...] = ()
    timeout_seconds: int = Field(default=300, ge=1, le=3_600)
    max_output_bytes: int = Field(default=65_536, ge=1, le=16_777_216)
    max_head_bytes: int = Field(default=0, ge=0, le=16_777_216)
    owner_tag: str | None = Field(default=None, min_length=1, max_length=128)
    artifact_path: str | None = Field(default=None, min_length=1)
    max_artifact_bytes: int = Field(default=67_108_864, ge=1, le=1_073_741_824)

    @model_validator(mode='after')
    def validate_head_limit(self) -> Self:
        if self.max_head_bytes > self.max_output_bytes:
            raise ValueError('max_head_bytes cannot exceed max_output_bytes')
        return self


class WorkspaceCommandResult(BaseModel):
    head: str
    tail: str
    omitted_bytes: int = Field(ge=0)
    exit_code: int | None
    timed_out: bool
    wall_time_ms: int = Field(ge=0)
    workspace_revision: int = Field(ge=1)
    artifact_bytes: int = Field(ge=0)
    artifact_dropped_bytes: int = Field(ge=0)
    artifact_error: str | None = None
    output_open: bool = False


type CommandJobStatus = Literal['running', 'exited', 'failed', 'timed_out', 'killed']
type CommandJobSignal = Literal['interrupt', 'terminate', 'kill']


class WorkspaceCommandJobRequest(BaseModel):
    command: str = Field(min_length=1, max_length=131_072)
    cwd: str | None = Field(default=None, min_length=1, max_length=4_096)
    env: dict[str, str] = Field(default_factory=dict)
    env_remove: tuple[str, ...] = ()
    timeout_seconds: int | None = Field(default=None, ge=1, le=86_400)
    pty: bool = False
    cols: int = Field(default=120, ge=1, le=1_000)
    rows: int = Field(default=40, ge=1, le=1_000)
    max_buffer_bytes: int = Field(default=1_048_576, ge=65_536, le=8_388_608)
    owner_tag: str | None = Field(default=None, min_length=1, max_length=128)


class WorkspaceCommandJobSnapshot(BaseModel):
    job_id: int = Field(ge=1)
    status: CommandJobStatus
    exit_code: int | None
    head: str
    tail: str
    omitted_bytes: int = Field(ge=0)
    next_offset: int = Field(ge=0)
    truncated_before: int = Field(ge=0)
    wall_time_ms: int = Field(ge=0)


class ReapedProcess(BaseModel):
    pid: int = Field(ge=1)
    owner_tag: str | None
    command_hash_prefix: str


class WorkspaceReapReport(BaseModel):
    stopped: tuple[ReapedProcess, ...] = ()
    skipped_live_owners: int = Field(default=0, ge=0)


class ShellWord(BaseModel):
    """A word after quote removal.

    With an expansion, `text` keeps the source of the expansion, and the shell can pass another text, no word, or many
    words. `expansion` is the last kind in this order that the word contains:

    - `pattern`: a glob, a tilde or braces.
    - `value`: the value of a parameter, a number, or the output of commands that `ParsedCommand` lists.
    - `other`: an expansion that can run or change something that `ParsedCommand` does not list, or a process
      substitution.
    """

    text: str
    expansion: Literal['none', 'pattern', 'value', 'other']

    @property
    def is_known(self) -> bool:
        return self.expansion == 'none'


class FileRedirect(BaseModel):
    operator: Literal['<', '>', '>>', '<>', '>|', '<&', '>&', '&>', '&>>']
    target: ShellWord


class SimpleCommand(BaseModel):
    words: tuple[ShellWord, ...]
    assignments: tuple[ShellWord, ...]
    redirects: tuple[FileRedirect, ...]
    here_texts: tuple[ShellWord, ...]


class CompoundCommand(BaseModel):
    kind: Literal[
        'arithmetic',
        'case',
        'coprocess',
        'for',
        'function',
        'group',
        'if',
        'subshell',
        'test',
        'until',
        'while',
    ]
    redirects: tuple[FileRedirect, ...]
    here_texts: tuple[ShellWord, ...]


class ParsedCommand(BaseModel):
    """What a command text can run, in source order, at each depth."""

    commands: tuple[SimpleCommand, ...]
    compounds: tuple[CompoundCommand, ...]
    rejected_texts: tuple[str, ...] = Field(
        description='The command substitutions that the parser rejects. The shell accepts one only when the command '
        'changes the shell options first.'
    )


class PossibleCommand(BaseModel):
    """A command that the text can run, for a check that denies or asks.

    A launcher such as `sudo` gives one entry for itself and one for its command. Each text that a shell reads also
    gives one entry for the complete text, without a program.
    """

    texts: tuple[str, ...] = Field(
        description='The command as written, and from its program on. Empty when the text only implies the arguments, '
        'as after `cd`.'
    )
    program: str = Field(description='The program without its folder, in lower case.')
    arguments: tuple[str, ...] = Field(description='The arguments, then each redirect as its operator and its target.')
    words: tuple[ShellWord, ...] = Field(default=(), description='The words as written, with the assignments.')
    redirects: tuple[FileRedirect, ...] = ()


class CertainCommand(BaseModel):
    """A command whose program is known for sure, for a check that allows. An argument can have an expansion."""

    words: tuple[ShellWord, ...]

    @property
    def program(self) -> str:
        """The program without its folder, in lower case."""
        return get_program(self.words[0].text)

    @property
    def exact_text(self) -> str | None:
        """The only text that the command can have, or `None` when it has an expansion."""
        return shlex.join(word.text for word in self.words) if all(word.is_known for word in self.words) else None

    @property
    def text(self) -> str:
        """The words, with a NUL character for each unknown word, so only a wildcard of a pattern covers it."""
        return ' '.join(word.text if word.is_known else '\0' for word in self.words)

    @property
    def known_parts(self) -> list[str]:
        """The parts of the text around the unknown words. Each unknown word can become another text or nothing."""
        # An expansion can give no word, and then its space is also not there.
        return self.text.replace(' \0', '\0').split('\0')


class CommandReading(BaseModel):
    """What a command text runs. A denial needs `possible`, and an approval needs `certain`."""

    possible: tuple[PossibleCommand, ...] | None = Field(
        default=None,
        description='Each command that the text can run, at each depth, or None when the reader cannot follow it. The '
        'shell can still run such a text, so a check must refuse it or ask.',
    )
    certain: tuple[CertainCommand, ...] = Field(
        default=(), description='All commands of the text, or nothing when it does not show for sure what runs.'
    )
    incomplete_reason: str | None = Field(default=None, description='Why `possible` is None.')
