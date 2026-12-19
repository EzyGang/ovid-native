import asyncio
import re
from pathlib import Path

import pytest

from ovid_native.files import HashlineEditRequest, WorkspaceCreateRequest, WorkspaceFileReadRequest
from ovid_native.search import GlobRequest
from ovid_native.workspace.errors import WorkspacePathError
from ovid_native.workspace.service import NativeWorkspaceSession


@pytest.mark.parametrize('form', ['configured', 'canonical'])
def test_file_tools_accept_absolute_paths_inside_either_root_form(tmp_path: Path, form: str) -> None:
    real = tmp_path / 'real'
    real.mkdir()
    link = tmp_path / 'link'
    link.symlink_to(real, target_is_directory=True)
    base = link if form == 'configured' else real.resolve()

    async def run() -> None:
        workspace = NativeWorkspaceSession(root=link, edit_mode='hashline')
        created = await workspace.files.create_file(
            WorkspaceCreateRequest(path=f'{base}/new.txt', content='one\ntwo\n')
        )
        observed = await workspace.files.read_file(WorkspaceFileReadRequest(path=f'{base}/new.txt'))
        assert observed.observation is not None
        header = f'{base}/new.txt'.replace('\\', '\\\\').replace(']', '\\]')
        await workspace.files.apply_hashline(
            HashlineEditRequest(
                input=f'*** Begin Patch\n[{header}#{observed.observation.tag}]\n'
                f'PUT 2:{observed.lines[1].short_hash}:\n+TWO\n*** End Patch\n'
            )
        )
        found = await workspace.search.glob(GlobRequest(patterns=(f'{base}/*.txt',)))

        assert created.changes[0].path == observed.path == 'new.txt'
        assert (real / 'new.txt').read_text() == 'one\nTWO\n'
        assert [match.path for match in found.matches] == ['new.txt']
        await workspace.close()

    asyncio.run(run())


def test_absolute_path_outside_the_root_names_the_root(tmp_path: Path) -> None:
    root = tmp_path / 'root'
    root.mkdir()
    (tmp_path / 'outside.py').write_text('x = 1\n')
    workspace = NativeWorkspaceSession(root=root)

    with pytest.raises(WorkspacePathError, match=f'path is outside the workspace root {re.escape(str(root))}'):
        asyncio.run(workspace.files.read_file(WorkspaceFileReadRequest(path=str(tmp_path / 'outside.py'))))
    asyncio.run(workspace.close())
