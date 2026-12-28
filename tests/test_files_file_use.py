import asyncio
from pathlib import Path

from ovid_core.agents import AgentDefinition, AgentFactory
from ovid_core.capabilities import CodeModeCapabilityConfig, ProviderCapability
from ovid_core.config.models import ModelConfig, OvidConfig
from ovid_core.messages import AgentMessage, NativeToolCallPart, ToolCallPart, ToolReturnPart
from ovid_core.read import ReadCapability
from ovid_core.routing.models import ModelRef
from ovid_core.services import AgentServices
from ovid_core.testing import ScriptedModel
from ovid_core.tools import ToolApproval
from ovid_core.usage import RequestUsage
from pydantic import JsonValue

from ovid_native.files import WorkspaceFilesCapability
from ovid_native.files.file_use import FileUse, collect_file_use
from ovid_native.workspace.service import NativeWorkspaceSession, create_workspace_binding


type Exchange = tuple[ToolCallPart, ToolReturnPart | None]


def build_exchange(
    name: str,
    arguments: str | dict[str, JsonValue],
    *,
    content: JsonValue = 'ok',
    metadata: JsonValue = None,
    outcome: str = 'success',
) -> Exchange:
    call_id = f'{name}-{arguments}'
    returned = ToolReturnPart.model_validate(
        {'tool_name': name, 'content': content, 'tool_call_id': call_id, 'metadata': metadata, 'outcome': outcome}
    )
    return ToolCallPart(tool_name=name, arguments=arguments, tool_call_id=call_id), returned


def build_history(*exchanges: Exchange) -> tuple[AgentMessage, ...]:
    calls = tuple(call for call, _ in exchanges)
    returns = tuple(returned for _, returned in exchanges if returned is not None)
    return (
        AgentMessage(role='response', parts=calls, request_usage=RequestUsage()),
        AgentMessage(role='request', parts=returns),
    )


def build_change(path: str, destination: str | None = None) -> dict[str, JsonValue]:
    return {'path': path, 'operation': 'move' if destination else 'update', 'destination': destination}


def test_an_agent_run_gives_the_files_of_its_calls_and_of_its_scripts(tmp_path: Path) -> None:
    for name in ('read.txt', 'both.txt'):
        (tmp_path / name).write_text('one\n')
    model = ScriptedModel(
        [('read', {'path': 'read.txt:1-1; missing.txt'}), ('read', {'path': 'both.txt'})],
        ('write', {'path': 'both.txt', 'content': 'two\n'}),
        ('run_code', {'code': "write(path='script.txt', content='x')"}),
        ('run_code', {'code': "write(path='failed.txt', content='x')\n1 / 0"}),
        'Done.',
    )
    workspace = NativeWorkspaceSession(root=tmp_path)
    definition = AgentDefinition[None, str](
        model=ModelRef(name='main'),
        deps_type=type(None),
        output_type=str,
        capabilities=(
            ReadCapability(),
            WorkspaceFilesCapability(),
            ProviderCapability(id='code', config=CodeModeCapabilityConfig(tools='no_approval')),
        ),
        services=AgentServices((create_workspace_binding(workspace),)),
        tool_approval=ToolApproval(required=False),
    )

    async def run() -> FileUse:
        config = OvidConfig(models={'main': ModelConfig(provider='test', model='scripted')})
        agent = await AgentFactory(config=config, model_factory=model).build(definition)
        result = await agent.run('Go.', deps=None)
        await workspace.close()
        return collect_file_use(result.messages)

    use = asyncio.run(run())

    assert (tmp_path / 'failed.txt').read_text() == 'x'
    assert use == FileUse(read_paths=('both.txt', 'read.txt'), changed_paths=('both.txt', 'failed.txt', 'script.txt'))
    assert use.render() == (
        '<read-files>\nread.txt\n</read-files>\n\n<modified-files>\nboth.txt\nfailed.txt\nscript.txt\n</modified-files>'
    )


def test_changed_paths_come_from_the_results_of_edits_and_rewrites() -> None:
    messages = build_history(
        build_exchange('edit', 'hashline', metadata={'changes': [build_change('a.py')]}),
        build_exchange('edit', 'move', metadata={'changes': [build_change('old.py', 'new.py'), 'invalid']}),
        build_exchange(
            'ast_edit_apply', {'proposal_id': 'p1'}, content={'result': {'files': [{'path': 'ast.py'}, 'invalid']}}
        ),
        build_exchange('edit', 'failed', metadata={'changes': [build_change('failed.py')]}, outcome='failed'),
        build_exchange('other', {'path': 'ignored.py'}),
        build_exchange('note', {}, metadata={'changed_paths': ['note.md', 7]}),
    )

    assert collect_file_use(messages).changed_paths == ('a.py', 'ast.py', 'new.py', 'note.md', 'old.py')


def test_a_call_without_a_result_or_metadata_counts_with_its_arguments() -> None:
    patch = '*** Begin Patch\n*** Delete File: gone.py\n*** End Patch'
    messages = build_history(
        build_exchange('read', {'path': 'b.py:1-20;c.py'}),
        build_exchange('read', {'path': 'd.py:0-x'}),
        build_exchange('read', {'path': 7}),
        build_exchange('read', '[]'),
        (ToolCallPart(tool_name='read', arguments='{"path": "e.py:3"}', tool_call_id='streamed'), None),
        (ToolCallPart(tool_name='edit', arguments=patch, tool_call_id='text'), None),
        (ToolCallPart(tool_name='edit', arguments='[x.py#ABCD]', tool_call_id='cut'), None),
        (ToolCallPart(tool_name='write', arguments={'path': 'new.py'}, tool_call_id='write'), None),
    )

    use = collect_file_use(messages)

    assert use.read_paths == ('b.py', 'c.py', 'e.py')
    assert use.changed_paths == ('gone.py', 'new.py')


def test_read_resources_are_apart_from_read_files() -> None:
    def build_metadata(resource: JsonValue, scheme: str = 'file', url: str = 'path') -> dict[str, JsonValue]:
        return {'url': url, 'scheme': scheme, 'resource': resource}

    targets: list[JsonValue] = [{'status': 'ok', 'path': 'e.py'}, {'status': 'error', 'path': 'no.py'}, 'invalid']
    messages = build_history(
        build_exchange('read', {'path': 'e.py;no.py'}, metadata=build_metadata({'kind': 'multi', 'targets': targets})),
        build_exchange('read', {'path': 'f.py'}, metadata=build_metadata({'status': 'ok', 'path': 'f.py'})),
        build_exchange('read', {'path': 'gone.py'}, metadata=build_metadata({'status': 'error'})),
        build_exchange('read', {'path': 'g.py:5,9-12'}, metadata=build_metadata({'text': 'other handler'})),
        build_exchange('read', {'path': 'skill://x'}, metadata=build_metadata({}, 'skill', 'skill://x')),
        build_exchange('read', {'path': 'no://y'}, metadata={'url': 'no://y', 'error': 'unsupported'}),
    )

    use = collect_file_use(messages)

    assert use == FileUse(read_paths=('e.py', 'f.py', 'g.py'), resource_urls=('skill://x',))
    assert '<read-resources>\nskill://x\n</read-resources>' in use.render()


def test_only_the_named_tools_count_and_provider_tools_never_do() -> None:
    renamed = build_history(
        build_exchange('open_file', {'path': 'read.py'}), build_exchange('save_file', {'path': 'changed.py'})
    )
    native = AgentMessage(
        role='response',
        parts=(NativeToolCallPart(tool_name='read', arguments={'path': 'remote.py'}, tool_call_id='native'),),
        request_usage=RequestUsage(),
    )

    use = collect_file_use((*renamed, native), read_tools=('open_file', 'read'), change_tools=('save_file',))

    assert use == FileUse(read_paths=('read.py',), changed_paths=('changed.py',))
    assert collect_file_use((*renamed, native)).render() == ''
