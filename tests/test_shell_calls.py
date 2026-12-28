import pytest
from ovid_core.credentials import MODEL_KEY_VARIABLES
from ovid_core.messages import ToolCallPart, ToolReturnPart
from pydantic import JsonValue, ValidationError

from ovid_native.shell.calls import format_shell_stub, read_shell_call
from ovid_native.shell.models import ShellArguments, ShellEnvironment


@pytest.mark.parametrize(
    ('arguments', 'error'),
    (
        ({'command': 'bad\x00command'}, 'NUL'),
        ({'command': 'true', 'env': {'INVALID-NAME': 'value'}}, 'invalid environment variable'),
        ({'command': 'true', 'env': {'VALID_NAME': 'bad\x00value'}}, 'NUL'),
        ({'command': 'true', 'timeout_seconds': 3_601}, 'less than or equal to 3600'),
    ),
)
def test_shell_arguments_refuse_what_no_command_can_get(arguments: dict[str, JsonValue], error: str) -> None:
    assert ShellArguments(command='printf ok', env={'VALID_NAME': 'value'}).timeout_seconds == 300
    with pytest.raises(ValidationError, match=error):
        ShellArguments.model_validate(arguments)


def test_the_environment_hides_the_model_keys_and_keeps_a_program_from_waiting() -> None:
    environment = ShellEnvironment()

    piped = environment.build_variables({'CI': 'false', 'CUSTOM': 'x'})
    terminal = environment.build_variables({}, pty=True)

    assert environment.removed == MODEL_KEY_VARIABLES
    assert (piped['PAGER'], piped['CI'], piped['CUSTOM'], piped['TERM']) == ('cat', 'false', 'x', 'dumb')
    assert (terminal['PAGER'], terminal['CI'], 'TERM' in terminal) == ('cat', 'true', False)
    assert ShellEnvironment(variables={'TERM': 'xterm'}).build_variables({}) == {'TERM': 'xterm', 'NO_COLOR': '1'}


@pytest.mark.parametrize(
    ('arguments', 'certain', 'possible'),
    (
        ({'command': 'git push'}, ['git push'], True),
        ({'command': 'git push', 'env': {}}, ['git push'], True),
        ({'command': 'git push', 'env': {'PATH': '/tmp'}}, [], True),
        ({'command': 'git push $(date)', 'pty': 'true'}, [], True),
        ({'command': 'git push', 'pty': True}, ['git push'], True),
        ({'command': 'eval eval eval eval git push'}, [], False),
    ),
)
def test_a_call_that_can_run_another_program_is_not_certain(
    arguments: dict[str, JsonValue], certain: list[str], possible: bool
) -> None:
    reading = read_shell_call(arguments)

    assert reading is not None
    assert [command.exact_text for command in reading.certain] == certain
    assert (reading.possible is not None) == possible


def test_a_call_without_a_command_has_no_reading() -> None:
    assert (read_shell_call({'cwd': 'docs'}), read_shell_call({'command': 7})) == (None, None)


@pytest.mark.parametrize(
    ('arguments', 'metadata', 'content', 'summary'),
    (
        ({'command': 'make'}, {'exit_code': 2, 'timed_out': False}, 'a\nb', 'bash `make`, exit code 2, 2 lines'),
        ('{"command": "sleep 9"}', {'exit_code': None, 'timed_out': True}, '', 'bash `sleep 9`, timed out, 0 lines'),
        (
            {'command': 'x' * 250},
            {'exit_code': 0, 'timed_out': False},
            'a',
            f'bash `{"x" * 200}…`, exit code 0, 1 lines',
        ),
        ('{"cwd": "."}', {'exit_code': 0}, 'a', None),
        ({'command': 'make'}, None, 'a', None),
        ({'command': 'make'}, {'exit_code': 0}, ['a'], None),
    ),
)
def test_the_stub_names_the_command_the_status_and_the_line_count(
    arguments: str | dict[str, JsonValue], metadata: JsonValue, content: JsonValue, summary: str | None
) -> None:
    call = ToolCallPart(tool_name='bash', arguments=arguments, tool_call_id='call')
    result = ToolReturnPart(tool_name='bash', content=content, tool_call_id='call', metadata=metadata)

    assert format_shell_stub(call, result) == summary
