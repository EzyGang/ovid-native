import os
from contextlib import chdir
from pathlib import Path

import pytest
from pytest_mock import MockerFixture

from ovid_native.discovery.programs import find_program


# Windows finds a program only with an extension of `PATHEXT`.
FILENAME = 'tool.bat' if os.name == 'nt' else 'tool'


def install_program(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    program = folder / FILENAME
    program.write_text('', encoding='utf-8')
    program.chmod(0o755)
    return program


@pytest.mark.parametrize('entry', ('', '.', 'bin', '<project>', '<project>/bin'))
def test_search_never_returns_a_program_of_the_project(tmp_path: Path, entry: str) -> None:
    project = tmp_path / 'project'
    install_program(project)
    install_program(project / 'bin')
    installed = install_program(tmp_path / 'installed')
    local = entry.replace('<project>', str(project))

    with chdir(project):
        alone = find_program('tool', outside=project, search_path=local)
        followed = find_program(
            'tool',
            outside=project,
            search_path=os.pathsep.join((local, str(tmp_path / 'empty'), str(installed.parent))),
        )

    assert alone is None
    assert followed is not None
    assert followed.samefile(installed)


@pytest.mark.skipif(os.name == 'nt', reason='Windows needs a privilege to create a symlink')
def test_search_refuses_a_link_into_the_project(tmp_path: Path) -> None:
    project = tmp_path / 'project'
    links = tmp_path / 'links'
    links.mkdir()
    (links / FILENAME).symlink_to(install_program(project))

    assert find_program('tool', outside=project, search_path=str(links)) is None


def test_search_reads_the_path_of_the_process(tmp_path: Path, mocker: MockerFixture) -> None:
    installed = install_program(tmp_path / 'installed')
    mocker.patch.dict(os.environ, {'PATH': str(installed.parent)})

    found = find_program('tool', outside=tmp_path / 'project')

    assert found is not None
    assert found.samefile(installed)
