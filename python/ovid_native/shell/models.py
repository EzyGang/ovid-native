import re

from ovid_core.credentials import MODEL_KEY_VARIABLES
from ovid_core.models import BaseModel
from pydantic import Field, field_validator


class ShellCommandArguments(BaseModel):
    command: str = Field(min_length=1, max_length=131_072)
    cwd: str | None = Field(default=None, min_length=1, max_length=4_096)
    env: dict[str, str] = Field(default_factory=dict)

    @field_validator('command')
    @classmethod
    def validate_command(cls, value: str) -> str:
        if '\x00' in value:
            raise ValueError('command cannot contain NUL bytes')
        return value

    @field_validator('env')
    @classmethod
    def validate_environment(cls, value: dict[str, str]) -> dict[str, str]:
        for name, content in value.items():
            if re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', name) is None:
                raise ValueError(f'invalid environment variable name: {name!r}')
            if '\x00' in content:
                raise ValueError(f'environment variable {name!r} cannot contain NUL bytes')
        return value


class ShellArguments(ShellCommandArguments):
    timeout_seconds: int = Field(default=300, ge=1, le=3_600)


class ShellScriptResult(BaseModel):
    exit_code: int | None = Field(description='None when the command did not exit by itself.')
    timed_out: bool
    output: str = Field(
        description='Merged standard output and standard error. A long output keeps its start and its end around a '
        'marker line.'
    )
    omitted_bytes: int
    artifact: str | None = Field(description='The artifact:// address of the full output, when it is saved.')
    notices: tuple[str, ...] = Field(
        description='Facts about incomplete or saved output, for example a background process that holds the output.'
    )


class ShellStartArguments(ShellCommandArguments):
    wait_seconds: int = Field(ge=0)
    timeout_seconds: int | None = Field(default=None, ge=1, le=86_400)
    pty: bool = False


class ShellStatusArguments(BaseModel):
    ids: tuple[str, ...] | None = None


class ShellOutputArguments(BaseModel):
    id: str = Field(min_length=1)
    wait_seconds: int = Field(default=0, ge=0)
    strip_ansi: bool = True


class ShellCancelArguments(BaseModel):
    id: str = Field(min_length=1)


class OutputLimit(BaseModel):
    """A longer output keeps its first `head_bytes` and its last `tail_bytes`."""

    head_bytes: int = Field(ge=0, le=8_388_608)
    tail_bytes: int = Field(ge=1, le=8_388_608)

    @property
    def max_bytes(self) -> int:
        return self.head_bytes + self.tail_bytes


class ShellLimits(BaseModel):
    output: OutputLimit = OutputLimit(head_bytes=16_384, tail_bytes=49_152)
    saved_output: OutputLimit = Field(
        default=OutputLimit(head_bytes=8_192, tail_bytes=16_384),
        description='The limit when an artifact store saves the full output.',
    )
    # The output of a script call stays in the script and not in the context of the model.
    script_output: OutputLimit = OutputLimit(head_bytes=262_144, tail_bytes=786_432)
    default_timeout_seconds: int = Field(
        default=300, ge=1, description='The limit of a call without its own. `max_timeout_seconds` also limits it.'
    )
    max_timeout_seconds: int = Field(default=3_600, ge=1, le=3_600)


class ShellEnvironment(BaseModel):
    """The changes to the environment of the host for each command. The `env` argument of a call comes last."""

    variables: dict[str, str] = Field(
        default={
            'PAGER': 'cat',
            'GIT_PAGER': 'cat',
            'MANPAGER': 'cat',
            'SYSTEMD_PAGER': 'cat',
            'PYTHONUNBUFFERED': '1',
            'GIT_EDITOR': 'true',
            'VISUAL': 'true',
            'EDITOR': 'true',
            'GIT_TERMINAL_PROMPT': '0',
            'CI': 'true',
        },
        description='The defaults keep a program from waiting for a user.',
    )
    removed: frozenset[str] = Field(default=MODEL_KEY_VARIABLES, description='Host variables that no command gets.')

    def build_variables(self, env: dict[str, str], *, pty: bool = False) -> dict[str, str]:
        plain = {} if pty else {'TERM': 'dumb', 'NO_COLOR': '1'}
        return {**plain, **self.variables, **env}


class ShellJobNames(BaseModel):
    """The names that the model, the client and the user see. The defaults of `start` to `cancel` are tool names."""

    start: str = 'shell_start'
    status: str = 'shell_status'
    output: str = 'shell_output'
    cancel: str = 'shell_cancel'
    capability: str = Field(default='ovid_native.shell_jobs', description='The `capability_id` of each event.')
    event: str = Field(default='shell_job', description='The start of each event name, as in `shell_job.started`.')
    limit: str = Field(default='max_jobs', description='The setting that a refusal of one more command names.')
