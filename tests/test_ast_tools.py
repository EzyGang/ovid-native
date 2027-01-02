from pathlib import Path
from typing import Any, cast

from ovid_core.tools.base import BaseTool
from shell_support import build_context
from tool_support import build_rewrite, create_source_toolset

from ovid_native.ast import (
    AstEditApplyTool,
    AstEditPreviewTool,
    AstLimits,
    AstRewriteApplyRequest,
    AstScanOptions,
    AstSearchRequest,
)
from ovid_native.ast.tools import AstGrepTool, AstSourceToolset
from ovid_native.files.edit_modes import EditMode
from ovid_native.workspace.service import NativeWorkspaceSession


async def create_source_grep_tool(workspace: NativeWorkspaceSession) -> BaseTool[None, Any, Any]:
    toolset = create_source_toolset(AstSourceToolset, workspace, workspace.ast, AstGrepTool)
    return (await toolset.get_tools(build_context().run))[0]


async def test_tools_execute_search_preview_and_apply(tmp_path: Path) -> None:
    source = tmp_path / 'sample.py'
    source.write_text('print(1)\n')
    async with NativeWorkspaceSession(root=tmp_path) as workspace:
        grep = await create_source_grep_tool(workspace)
        preview_tool = AstEditPreviewTool[None](provider=workspace.ast)
        apply_tool = AstEditApplyTool[None](provider=workspace.ast)

        search = await grep.execute(build_context(), AstSearchRequest(pattern='print($A)'))
        assert search.content['result']['matches'][0]['text'] == 'print(1)'

        preview = await preview_tool.execute(
            build_context(),
            build_rewrite('print($A)', 'log($A)', 'sample.py', language='python'),
        )
        assert preview.content['preview']['total_replacements'] == 1
        proposal_id = preview.content['preview']['proposal_id']

        applied = await apply_tool.execute(build_context(), AstRewriteApplyRequest(proposal_id=proposal_id))
        assert applied.content['result']['files'][0]['path'] == 'sample.py'
        assert source.read_text() == 'log(1)\n'


async def test_hashline_ast_grep_content_reports_pagination_skips_issues_and_empty_results(tmp_path: Path) -> None:
    (tmp_path / 'broken.py').write_text('def (\n')
    (tmp_path / 'notes.txt').write_text('print(9)\n')
    (tmp_path / 'sample.py').write_text('print(1)\nprint(2)\nprint(3)\n')
    async with NativeWorkspaceSession(
        root=tmp_path, ast_limits=AstLimits(max_matches=2), edit_mode=EditMode.HASHLINE
    ) as workspace:
        grep = await create_source_grep_tool(workspace)

        first = await grep.execute(build_context(), AstSearchRequest(pattern='print($A)', limit=1))
        past_end = await grep.execute(build_context(), AstSearchRequest(pattern='print($A)', offset=5))
        missing = await grep.execute(
            build_context(), AstSearchRequest(pattern='absent($A)', scan=AstScanOptions(paths=('sample.py',)))
        )

        issues = [
            'Skipped files with no supported language: 1.',
            'Issue: broken.py: source contains syntax-tree error nodes.',
            'Issue: search stopped at the 2 match limit.',
        ]
        assert cast(str, first.content).split('\n\n')[-1].splitlines() == [
            'Matches 1-1 of 2 shown: continue with offset=1.',
            *issues,
        ]
        assert cast(str, past_end.content).splitlines() == ['No matches at offset=5 (2 in total).', *issues]
        assert missing.content == 'No matches (1 files searched).'
