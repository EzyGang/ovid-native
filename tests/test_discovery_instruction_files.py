import asyncio
from pathlib import Path

from ovid_native.discovery.instruction_files import (
    InstructionFiles,
    InstructionFilesRequest,
    load_instruction_files,
    render_instruction_files,
)
from ovid_native.discovery.models import NamedFileDiscoveryRequest, TextFile


def write_files(folder: Path, files: dict[str, str]) -> None:
    for name, content in files.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding='utf-8')


def load(folder: Path, request: InstructionFilesRequest) -> InstructionFiles:
    return asyncio.run(load_instruction_files(folder, request))


def test_files_come_from_the_repository_root_down_to_the_folder(tmp_path: Path) -> None:
    write_files(
        tmp_path,
        {
            'user/RULES.md': 'user',
            'AGENTS.md': 'above the repository',
            'repository/.git': 'gitdir: elsewhere',
            'repository/AGENTS.md': 'repository',
            'repository/packages/AGENTS.md': 'packages',
            'repository/packages/app/AGENTS.md': 'app',
            'repository/packages/app/.github/copilot-instructions.md': 'copilot',
            'repository/packages/app/CLAUDE.md': 'claude',
            'repository/packages/app/src/AGENTS.md': 'source',
            'repository/packages/app/vendor/AGENTS.md': 'vendor',
        },
    )
    repository = tmp_path / 'repository'
    request = InstructionFilesRequest(
        first_files=(tmp_path / 'user' / 'RULES.md', tmp_path / 'user' / 'missing.md'),
        folder_names=('CLAUDE.md', '.github/copilot-instructions.md'),
        nested=NamedFileDiscoveryRequest(filename='AGENTS.md', exclude_directories=('vendor',)),
    )

    found = load(repository / 'packages' / 'app', request)
    alone = load(repository / 'packages', InstructionFilesRequest(ancestor_names=(), folder_names=('AGENTS.md',)))

    assert [file.content for file in found.files] == ['user', 'repository', 'packages', 'app', 'claude', 'copilot']
    assert found.files[1].path == repository / 'AGENTS.md'
    assert (found.nested_paths, found.nested_complete, found.skipped) == (('src/AGENTS.md',), True, ())
    assert ([file.content for file in alone.files], alone.nested_paths) == (['packages'], ())


def test_a_folder_without_a_repository_uses_files_above_it_only_with_a_fallback_root(tmp_path: Path) -> None:
    write_files(tmp_path, {'AGENTS.md': 'outside', 'home/AGENTS.md': 'home', 'home/work/app/AGENTS.md': 'app'})
    folder, marker = tmp_path / 'home' / 'work' / 'app', '.no-such-marker'

    def list_contents(fallback_root: Path | None) -> list[str]:
        request = InstructionFilesRequest(root_marker=marker, fallback_root=fallback_root)
        return [file.content for file in load(folder, request).files]

    assert list_contents(None) == ['app']
    assert list_contents(tmp_path / 'home') == ['home', 'app']
    assert list_contents(tmp_path / 'other') == ['app']


def test_the_last_of_equal_files_stays_and_an_empty_file_goes_away(tmp_path: Path) -> None:
    write_files(tmp_path, {'user.md': 'shared', '.git': '', 'AGENTS.md': 'shared', 'CLAUDE.md': ''})

    found = load(tmp_path, InstructionFilesRequest(first_files=(tmp_path / 'user.md',), folder_names=('CLAUDE.md',)))

    assert found.files == (TextFile(path=tmp_path / 'AGENTS.md', content='shared'),)


def test_an_unreadable_or_large_file_is_reported_and_the_others_stay(tmp_path: Path) -> None:
    write_files(tmp_path, {'.git': '', 'AGENTS.md': 'rules', 'LARGE.md': 'x' * 100})
    (tmp_path / 'CLAUDE.md').write_bytes(b'caf\xe9')

    found = load(tmp_path, InstructionFilesRequest(folder_names=('CLAUDE.md', 'LARGE.md'), max_bytes=99))

    assert [file.content for file in found.files] == ['rules']
    assert [(file.path.name, file.reason) for file in found.skipped] == [
        ('CLAUDE.md', 'not valid UTF-8 text'),
        ('LARGE.md', 'larger than 99 bytes'),
    ]


def test_rendered_text_names_each_file_and_an_incomplete_search(tmp_path: Path) -> None:
    write_files(tmp_path, {'one/AGENTS.md': '1', 'two/AGENTS.md': '2'})
    nested = load(tmp_path, InstructionFilesRequest(nested=NamedFileDiscoveryRequest(filename='AGENTS.md', limit=1)))
    files = InstructionFiles(files=(TextFile(path=Path('a&b.md'), content='Use <tabs>.'),))

    assert render_instruction_files(InstructionFiles()) == ''
    assert render_instruction_files(files, files_tag='rules', files_text='Obey.') == (
        '<rules>\nObey.\n<file path="a&amp;b.md">\nUse <tabs>.\n</file>\n</rules>'
    )
    assert render_instruction_files(nested, nested_tag='more', nested_text='Read:', incomplete_text='And others.') == (
        '<more>\nRead:\n- one/AGENTS.md\n- And others.\n</more>'
    )
