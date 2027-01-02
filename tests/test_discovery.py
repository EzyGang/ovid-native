import os
from pathlib import Path

import pytest

from ovid_native.discovery.errors import FileDiscoveryConfigurationError
from ovid_native.discovery.models import DEVELOPMENT_DIRECTORY_EXCLUSIONS, NamedFileDiscoveryRequest
from ovid_native.discovery.operations import discover_named_files, read_text_files


async def test_named_discovery_excludes_only_requested_directories(tmp_path: Path) -> None:
    for directory in ('dist', 'src', 'vendor'):
        (tmp_path / directory).mkdir()
        (tmp_path / directory / 'AGENTS.md').write_text(directory, encoding='utf-8')

    async def discover(exclude_directories: tuple[str, ...]) -> tuple[str, ...]:
        request = NamedFileDiscoveryRequest(filename='AGENTS.md', exclude_directories=exclude_directories)
        return (await discover_named_files(root=tmp_path, request=request)).paths

    assert await discover(()) == ('dist/AGENTS.md', 'src/AGENTS.md', 'vendor/AGENTS.md')
    assert await discover(('vendor',)) == ('dist/AGENTS.md', 'src/AGENTS.md')
    assert await discover(DEVELOPMENT_DIRECTORY_EXCLUSIONS) == ('src/AGENTS.md', 'vendor/AGENTS.md')


@pytest.mark.skipif(os.name == 'nt', reason='Windows has no permission bits, named pipes or free symlinks')
async def test_text_read_skips_each_unreadable_file_with_its_reason(tmp_path: Path) -> None:
    readable = tmp_path / 'AGENTS.md'
    readable.write_text('rules', encoding='utf-8')
    locked = tmp_path / 'locked.md'
    locked.write_text('locked', encoding='utf-8')
    locked.chmod(0)
    loop = tmp_path / 'loop.md'
    loop.symlink_to(loop)
    pipe = tmp_path / 'pipe.md'
    os.mkfifo(pipe)
    large = tmp_path / 'large.md'
    large.write_bytes(b'x' * 1_048_577)
    below_file = readable / 'copilot-instructions.md'

    batch = await read_text_files((locked, loop, pipe, large, below_file, readable))
    raised_limit = await read_text_files((large,), max_bytes=1_048_577)

    assert [file.path for file in batch.files] == [readable]
    reasons = {file.path: file.reason for file in batch.skipped}
    assert list(reasons) == [locked, loop, pipe, large, below_file]
    assert reasons[locked].startswith('Permission denied')
    assert 'symbolic links' in reasons[loop]
    assert reasons[pipe] == 'not a regular file'
    assert reasons[large] == 'larger than 1048576 bytes'
    assert reasons[below_file].startswith('Not a directory')
    assert [file.path for file in raised_limit.files] == [large]


async def test_standalone_discovery_translates_configuration_errors(tmp_path: Path) -> None:
    with pytest.raises(FileDiscoveryConfigurationError, match='must be one file name'):
        await discover_named_files(root=tmp_path, request=NamedFileDiscoveryRequest(filename='../AGENTS.md'))
