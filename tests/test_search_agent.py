from pathlib import Path
from typing import Any, cast

from ovid_core.testing import ScriptedModel
from shell_support import build_shell_agent, get_tool_returns, run_in_workspace

from ovid_native.ast import AstCapability
from ovid_native.fff import FffCapability
from ovid_native.search import SearchCapability
from ovid_native.workspace.service import NativeWorkspaceSession


def test_search_capability_runs_through_real_agent_factory(tmp_path: Path) -> None:
    (tmp_path / 'a.txt').write_text('needle\nneedle\n')
    (tmp_path / 'b.txt').write_text('needle b\n')
    (tmp_path / 'oversized.txt').write_text(f'needle {"x" * 50}\n')
    (tmp_path / 'binary.txt').write_bytes(b'nee\0dle')
    (tmp_path / '.hidden.txt').write_text('needle hidden\n')
    (tmp_path / '.gitignore').write_text('ignored.txt\n')
    (tmp_path / 'ignored.txt').write_text('needle ignored\n')
    (tmp_path / 'sample.py').write_text("print('needle')\n")
    paths = ['a.txt', 'b.txt', 'binary.txt', 'oversized.txt']
    page = {
        'pattern': 'needle',
        'scan': {'paths': paths},
        'file_limit': 2,
        'matches_per_file': 1,
        'max_file_bytes': 16,
    }
    model = ScriptedModel(
        [('load_capability', {'id': 'ovid_native.ast'}), ('load_capability', {'id': 'ovid_native.fff'})],
        ('glob', {'patterns': ['*.txt'], 'order': 'path'}),
        ('grep', page),
        ('grep', {**page, 'file_offset': 2}),
        ('ast_grep', {'pattern': 'print($VALUE)', 'language': 'python', 'scan': {'paths': ['sample.py']}}),
        ('find_files', {'query': 'sample'}),
        'searched',
    )
    capabilities = (SearchCapability[None](), AstCapability[None](), FffCapability[None](include_grep=False))

    async def scenario(workspace: NativeWorkspaceSession) -> None:
        agent = await build_shell_agent(model, workspace, capabilities=capabilities)
        result = await agent.run('Discover files and search for needle.', deps=None)

        assert result.output == 'searched'
        [service] = agent.diagnostics.services
        assert service.identity == workspace.id.root
        assert service.consumers == ('ovid_native.search', 'ovid_native.ast', 'ovid_native.fff')

    run_in_workspace(tmp_path, scenario)

    assert model.visible_tools[0] == {'load_capability', 'glob', 'grep'}
    assert model.visible_tools[1] - {'load_capability'} == {
        'ast_edit_apply',
        'ast_edit_preview',
        'ast_grep',
        'find_files',
        'glob',
        'grep',
        'multi_grep',
    }
    returns = [part for part in get_tool_returns(model.requests[-1]) if part.tool_name != 'load_capability']
    globbed, first, second, parsed, found = (cast('dict[str, Any]', part.content)['result'] for part in returns)
    assert [match['path'] for match in globbed['matches']] == paths
    assert [file['path'] for file in first['files']] == ['a.txt', 'b.txt']
    assert all(len(file['matches']) == 1 for file in first['files'])
    assert first['next_file_offset'] == 2
    assert second['files'][0]['path'] == 'oversized.txt'
    assert second['files'][0]['coverage']['complete'] is False
    assert second['skipped_binary_files'] == 1
    assert parsed['matches'][0]['path'] == 'sample.py'
    assert found['matches'][0]['path'] == 'sample.py'
