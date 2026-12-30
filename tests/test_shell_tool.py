import asyncio
import os
import threading
import time
from datetime import timedelta
from pathlib import Path

import pytest
from command_support import build_python_command
from ovid_core.artifacts import FileArtifactStore
from ovid_core.errors import ToolExecutionError
from ovid_core.redaction import SecretRedactor
from ovid_core.tools import ToolApproval, ToolExecutionContext, ToolResult
from pydantic import JsonValue
from pytest_mock import MockerFixture
from shell_support import SECRET, build_context, run_in_workspace

from ovid_native.command.errors import CommandExecutionError
from ovid_native.command.models import WorkspaceCommandRequest, WorkspaceCommandResult
from ovid_native.shell.capability import ShellCapability
from ovid_native.shell.models import OutputLimit, ShellEnvironment, ShellLimits, ShellScriptResult
from ovid_native.shell.tool import ShellTool
from ovid_native.workspace.models import WorkspaceSession
from ovid_native.workspace.service import NativeWorkspaceSession


def build_tool(workspace: WorkspaceSession, **fields: object) -> ShellTool[None]:
    [tool] = ShellCapability[None](**fields)._contribute(workspace).tools
    assert isinstance(tool, ShellTool)
    return tool


def build_result(**fields: object) -> WorkspaceCommandResult:
    values = {
        'head': '',
        'tail': '',
        'omitted_bytes': 0,
        'exit_code': 0,
        'timed_out': False,
        'wall_time_ms': 3,
        'workspace_revision': 1,
        'artifact_bytes': 0,
        'artifact_dropped_bytes': 0,
        **fields,
    }
    return WorkspaceCommandResult(**values)


class FakeCommands:
    """Answer each request with the next result, and write the artifact file as the native engine does."""

    def __init__(self, *results: WorkspaceCommandResult | Exception) -> None:
        self.requests: list[WorkspaceCommandRequest] = []
        self._results = iter(results)

    async def execute(self, request: WorkspaceCommandRequest) -> WorkspaceCommandResult:
        self.requests.append(request)
        result = next(self._results)
        if isinstance(result, Exception):
            raise result
        if request.artifact_path is not None:
            Path(request.artifact_path).write_text(f'Use {SECRET}.\n')
        return result


def run_fake(
    folder: Path,
    commands: FakeCommands,
    context: ToolExecutionContext[None],
    arguments: dict[str, JsonValue],
    **fields: object,
) -> ToolResult:
    async def run() -> ToolResult:
        workspace = NativeWorkspaceSession(root=folder, command_provider=commands)
        try:
            tool = build_tool(workspace, **fields)
            return await tool.execute(context, tool.args_type(**arguments))
        finally:
            await workspace.close()

    return asyncio.run(run())


def test_the_tool_asks_by_default_and_describes_its_limits(tmp_path: Path) -> None:
    async def scenario(workspace: NativeWorkspaceSession) -> tuple[ShellTool[None], ShellTool[None]]:
        store = FileArtifactStore(tmp_path / 'artifacts', keep_for=timedelta(days=1))
        limits = ShellLimits(output=OutputLimit(head_bytes=0, tail_bytes=1_000), max_timeout_seconds=60)
        environment = ShellEnvironment(removed=frozenset())
        return build_tool(workspace, artifacts=store), build_tool(workspace, limits=limits, environment=environment)

    default, own = run_in_workspace(tmp_path, scenario)

    assert default.approval == ToolApproval(required=True, reason='Run a shell command')
    assert (default.build_descriptor(source='test').name, default.timeout_seconds) == ('shell', 3_605)
    assert 'Output over 24 KiB keeps the first 8 KiB and the last 16 KiB' in default.description
    assert 'artifact://' in default.description
    assert 'API keys' in default.description
    assert 'Output over 1000 bytes keeps the first 0 bytes and the last 1000 bytes' in own.description
    assert ('artifact://' in own.description, 'API keys' in own.description) == (False, False)
    schema = own.args_type.model_json_schema()['properties']['timeout_seconds']
    assert (own.timeout_seconds, schema['default'], schema['maximum']) == (65, 60, 60)


def test_a_command_gets_its_folder_its_environment_and_an_owner_tag_that_fits(tmp_path: Path) -> None:
    commands = FakeCommands(build_result(head='val', tail='ue\r\n', exit_code=7))
    arguments = {'command': 'printf value', 'cwd': 'nested', 'env': {'CI': 'false', 'CUSTOM': 'value'}}

    result = run_fake(tmp_path, commands, build_context(tool_call_id='c' * 200), arguments)

    [request] = commands.requests
    assert (request.command, request.cwd, request.timeout_seconds) == ('printf value', 'nested', 300)
    assert (request.max_output_bytes, request.max_head_bytes, request.artifact_path) == (65_536, 16_384, None)
    assert (request.env['PAGER'], request.env['CUSTOM'], request.env['CI']) == ('cat', 'value', 'false')
    assert 'OPENAI_API_KEY' in request.env_remove
    assert request.owner_tag == 'c' * 128
    assert result.content == 'value\nCommand exited with code 7.'
    assert result.metadata == {'exit_code': 7, 'timed_out': False, 'omitted_bytes': 0, 'wall_time_ms': 3}


def test_a_failure_of_the_engine_becomes_a_failure_of_the_tool(tmp_path: Path) -> None:
    commands = FakeCommands(CommandExecutionError('safe failure'))

    with pytest.raises(ToolExecutionError, match='safe failure'):
        run_fake(tmp_path, commands, build_context(), {'command': 'false'})


@pytest.mark.parametrize(
    ('fields', 'content', 'omitted'),
    (
        ({}, '(no output)\nCommand exited with code 0.', 0),
        (
            {'exit_code': None, 'timed_out': True, 'omitted_bytes': 4_096, 'output_open': True},
            '[… 4096 bytes omitted …]\nCommand timed out after 9 seconds.\n'
            'A background process still holds the output. The result does not contain its later output.',
            4_096,
        ),
        # The omission starts at a line end, so the marker has its own line.
        (
            {'head': 'FIRST\nxé€', 'tail': '😀 filler\nLAST\n', 'omitted_bytes': 100},
            'FIRST\n[… 106 bytes omitted …]\n😀 filler\nLAST\nCommand exited with code 0.',
            106,
        ),
        (
            {'head': 'no line end', 'tail': 'end', 'omitted_bytes': 5},
            '[… 16 bytes omitted …]\nend\nCommand exited with code 0.',
            16,
        ),
    ),
)
def test_a_result_tells_how_the_command_ended_and_what_is_missing(
    tmp_path: Path, fields: dict[str, JsonValue], content: str, omitted: int
) -> None:
    commands = FakeCommands(build_result(**fields))

    result = run_fake(tmp_path, commands, build_context(), {'command': 'make', 'timeout_seconds': 9})

    assert (result.content, result.metadata['omitted_bytes']) == (content, omitted)


@pytest.mark.parametrize(
    ('saved', 'dropped', 'error', 'notice'),
    (
        (0, 0, None, None),
        (30_000, 0, None, 'The full output has 30,000 bytes. See {address}.'),
        (64, 6, None, 'dropped the last 6 bytes. The artifact keeps the first 64 bytes.'),
        (64, 0, 'disk full', 'The full output could not be saved: disk full'),
    ),
)
def test_a_long_output_is_saved_without_secrets_and_the_result_names_it(
    tmp_path: Path, saved: int, dropped: int, error: str | None, notice: str | None
) -> None:
    fields = {'head': 'first\n', 'tail': 'last\n', 'omitted_bytes': 10}
    commands = FakeCommands(
        build_result(**fields, artifact_bytes=saved, artifact_dropped_bytes=dropped, artifact_error=error)
    )
    store = FileArtifactStore(tmp_path / 'artifacts', keep_for=timedelta(days=1))

    result = run_fake(
        tmp_path, commands, build_context(), {'command': 'make'}, artifacts=store, saved_notice='See {address}.'
    )

    [request] = commands.requests
    file = Path(str(request.artifact_path))
    address = f'artifact://{file.stem}'
    content = str(result.content)
    assert (request.max_output_bytes, request.max_head_bytes) == (24_576, 8_192)
    assert content.startswith('first\n[… 10 bytes omitted …]\nlast\nCommand exited with code 0.')
    assert content.endswith('Command exited with code 0.' if notice is None else notice.format(address=address))
    assert result.metadata.get('artifact') == (address if saved and error is None else None)
    if result.metadata.get('artifact'):
        assert file.read_text() == 'Use [secret: key].\n'
    if error is not None:
        assert not file.exists()


def test_an_output_that_cannot_be_redacted_is_not_kept(tmp_path: Path, mocker: MockerFixture) -> None:
    mocker.patch.object(SecretRedactor, 'redact_file', side_effect=OSError('disk full'))
    commands = FakeCommands(build_result(omitted_bytes=10, artifact_bytes=18))
    store = FileArtifactStore(tmp_path / 'artifacts', keep_for=timedelta(days=1))

    result = run_fake(tmp_path, commands, build_context(), {'command': 'make'}, artifacts=store)

    assert str(result.content).endswith('The full output could not be saved: disk full')
    assert list((tmp_path / 'artifacts').glob('*/*')) == []


@pytest.mark.parametrize('phase', ('run', 'redaction'))
def test_a_cancelled_call_leaves_no_output_file(tmp_path: Path, mocker: MockerFixture, phase: str) -> None:
    folder = tmp_path / 'artifacts'
    store = FileArtifactStore(folder, keep_for=timedelta(days=1))
    redacting = threading.Event()
    redact_file = SecretRedactor.redact_file

    def redact_slowly(redactor: SecretRedactor, path: Path) -> None:
        redacting.set()
        time.sleep(0.3)
        redact_file(redactor, path)

    mocker.patch.object(SecretRedactor, 'redact_file', autospec=True, side_effect=redact_slowly)
    script = f'import time; print("{SECRET}\\n" * 2_000, flush=True); time.sleep({30 if phase == "run" else 0})'

    async def scenario(workspace: NativeWorkspaceSession) -> None:
        tool = build_tool(workspace, artifacts=store)
        arguments = tool.args_type(command=build_python_command(script))
        call = asyncio.create_task(tool.execute(build_context(), arguments))
        while not (redacting.is_set() if phase == 'redaction' else list(folder.glob('*/*'))):
            await asyncio.sleep(0.01)

        call.cancel()
        with pytest.raises(asyncio.CancelledError):
            await call

    run_in_workspace(tmp_path, scenario)

    assert list(folder.glob('*/*')) == []


def test_a_command_that_reaches_its_time_limit_saves_its_output_without_secrets(tmp_path: Path) -> None:
    folder = tmp_path / 'artifacts'
    store = FileArtifactStore(folder, keep_for=timedelta(days=1))
    script = f'import time; print("{SECRET}\\n" * 2_000, flush=True); time.sleep(30)'

    async def scenario(workspace: NativeWorkspaceSession) -> ToolResult:
        tool = build_tool(workspace, artifacts=store)
        arguments = tool.args_type(command=build_python_command(script), timeout_seconds=2)
        return await tool.execute(build_context(), arguments)

    result = run_in_workspace(tmp_path, scenario)

    [file] = folder.glob('*/*')
    assert (result.metadata['timed_out'], result.metadata['artifact']) == (True, f'artifact://{file.stem}')
    assert file.read_text().split() == ['[secret:', 'key]'] * 2_000


def test_a_script_call_gets_the_large_limits_and_the_facts_as_fields(tmp_path: Path) -> None:
    fields = {'head': 'first\n', 'tail': 'last\n', 'omitted_bytes': 10, 'exit_code': None, 'timed_out': True}
    commands = FakeCommands(build_result(**fields, artifact_bytes=2_000_000, output_open=True))
    store = FileArtifactStore(tmp_path / 'artifacts', keep_for=timedelta(days=1))

    result = run_fake(tmp_path, commands, build_context(script_call=True), {'command': 'make'}, artifacts=store)

    [request] = commands.requests
    script_result = ShellScriptResult.model_validate(result.content)
    assert (request.max_output_bytes, request.max_head_bytes) == (1_048_576, 262_144)
    assert script_result.output == 'first\n[… 10 bytes omitted …]\nlast\n'
    assert (script_result.exit_code, script_result.timed_out, script_result.omitted_bytes) == (None, True, 10)
    assert script_result.artifact == f'artifact://{Path(str(request.artifact_path)).stem}'
    assert [notice.partition('.')[0] for notice in script_result.notices] == [
        'A background process still holds the output',
        'The full output has 2,000,000 bytes',
    ]


def test_a_real_command_shows_no_model_key_and_no_part_of_a_known_secret(tmp_path: Path, mocker: MockerFixture) -> None:
    mocker.patch.dict(os.environ, {'OPENAI_API_KEY': SECRET})
    (tmp_path / 'keys.txt').write_text(f'{SECRET}\n' * 200)
    limits = ShellLimits(output=OutputLimit(head_bytes=500, tail_bytes=500))

    async def scenario(workspace: NativeWorkspaceSession) -> list[str]:
        tool = build_tool(workspace, limits=limits)
        commands = ('echo "<$OPENAI_API_KEY>"', 'cat keys.txt')
        return [str((await tool.execute(build_context(), tool.args_type(command=c))).content) for c in commands]

    variable, long = run_in_workspace(tmp_path, scenario)

    assert variable == '<>\nCommand exited with code 0.'
    assert '[secret: key]' in long
    assert not [start for start in range(len(SECRET) - 5) if SECRET[start : start + 6] in long]


@pytest.mark.parametrize(
    ('command', 'changed'),
    (
        ('echo x > new.txt; echo y >> old.txt', ['new.txt', 'old.txt']),
        ('bash -c "echo x > new.txt"', ['new.txt']),
        ('echo x > new.txt; rm new.txt', []),
        ('cat < old.txt; echo x 2> /dev/null; echo x > "$NAME"', []),
        ('false && echo x > old.txt', []),
        ('echo x > ../outside.txt', ['{outside}']),
        ('echo x > missing/a.txt', []),
        ('touch other.txt', []),
    ),
)
def test_a_command_reports_the_files_that_its_redirects_changed(
    tmp_path: Path, command: str, changed: list[str]
) -> None:
    project = tmp_path.resolve() / 'project'
    (project / 'sub').mkdir(parents=True)
    (project / 'old.txt').write_text('old\n')
    outside = (tmp_path.resolve() / 'outside.txt').as_posix()

    async def scenario(workspace: NativeWorkspaceSession) -> tuple[ToolResult, ToolResult]:
        tool = build_tool(workspace)
        first = await tool.execute(build_context(), tool.args_type(command=command, env={'NAME': 'named.txt'}))
        nested = await tool.execute(
            build_context(script_call=True), tool.args_type(command='echo x > a.txt', cwd='sub')
        )
        return first, nested

    result, nested = run_in_workspace(project, scenario)

    expected = [path.format(outside=outside) for path in changed]
    assert result.metadata.get('changed_paths', []) == expected
    assert nested.metadata == {'changed_paths': ['sub/a.txt']}


def test_a_workspace_without_a_root_reports_no_changed_file(tmp_path: Path, mocker: MockerFixture) -> None:
    session = mocker.Mock(root=None, command=FakeCommands(build_result()))
    tool = build_tool(session)

    result = asyncio.run(tool.execute(build_context(), tool.args_type(command='echo x > a.txt')))

    assert 'changed_paths' not in result.metadata
