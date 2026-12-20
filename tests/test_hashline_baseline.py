import asyncio
import re
from pathlib import Path

import pytest

from ovid_native.files.hashline import parse_hashline
from ovid_native.files.models import HashlineEditRequest, WorkspaceFileReadRequest
from ovid_native.workspace.errors import WorkspacePatchError
from ovid_native.workspace.service import NativeWorkspaceSession


ROUTE = 'app/api/exceptions/[id]/resolve/route.ts'
SECTIONS = (
    ('lib/filter.ts', 'PUT <1:hh:\n+import\nPUT 4:hh:\n+four\nPUT 9:hh.=19:hh:\n+apply\n'),
    ('app/inventory/page.tsx', 'PUT 8:hh.=11:hh:\n+holds\n'),
    (ROUTE, 'PUT 1:hh:\n+import after\nPUT 14:hh.=19:hh:\n+after()\n'),
)


def build_lines(count: int) -> list[str]:
    return [f'line {number}' for number in range(1, count + 1)]


async def bind_section(workspace: NativeWorkspaceSession, path: str, header: str, statements: str) -> str:
    observed = await workspace.files.read_file(WorkspaceFileReadRequest(path=path))
    assert observed.observation is not None
    hashes = {line.line_number: line.short_hash for line in observed.lines}
    bound = re.sub(r'\b(\d+):hh\b', lambda match: f'{match[1]}:{hashes[int(match[1])]}', statements)
    return f'[{header}#{observed.observation.tag}]\n{bound}'


@pytest.mark.parametrize(
    ('envelope', 'route_header'),
    [
        ('one per section', ROUTE),
        ('shared', ROUTE.replace('[', '\\[').replace(']', '\\]')),
        ('none', ROUTE),
        ('shared with blank lines', ROUTE),
        ('none with blank lines', ROUTE),
    ],
)
def test_baseline_envelopes_and_bracket_paths_apply(tmp_path: Path, envelope: str, route_header: str) -> None:
    async def run() -> None:
        sizes = {'lib/filter.ts': 20, 'app/inventory/page.tsx': 12, ROUTE: 20}
        for path, count in sizes.items():
            (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
            (tmp_path / path).write_text(''.join(f'{line}\n' for line in build_lines(count)))
        workspace = NativeWorkspaceSession(root=tmp_path, edit_mode='hashline')
        headers = {**{path: path for path in sizes}, ROUTE: route_header}
        sections = [await bind_section(workspace, path, headers[path], statements) for path, statements in SECTIONS]
        patch = {
            'one per section': ''.join(f'*** Begin Patch\n{section}*** End Patch\n' for section in sections),
            'shared': f'*** Begin Patch\n{"".join(sections)}*** End Patch\n',
            'none': ''.join(sections),
            'shared with blank lines': f'\n\n*** Begin Patch\n{"".join(sections)}*** End Patch\n\n\n',
            'none with blank lines': f'\r\n{"".join(sections)}\n\n',
        }[envelope]

        await workspace.files.apply_hashline(HashlineEditRequest(input=patch))
        await workspace.close()

        filter_lines, page_lines, route_lines = build_lines(20), build_lines(12), build_lines(20)
        assert (tmp_path / 'lib/filter.ts').read_text().splitlines() == [
            'import',
            *filter_lines[:3],
            'four',
            *filter_lines[4:8],
            'apply',
            filter_lines[19],
        ]
        assert (tmp_path / 'app/inventory/page.tsx').read_text().splitlines() == [*page_lines[:7], 'holds', 'line 12']
        assert (tmp_path / ROUTE).read_text().splitlines() == [
            'import after',
            *route_lines[1:13],
            'after()',
            route_lines[19],
        ]

    asyncio.run(run())


def test_put_without_body_names_the_statement_and_the_fix() -> None:
    with pytest.raises(WorkspacePatchError) as missing_body:
        parse_hashline(
            '*** Begin Patch\n'
            '[app/exceptions/page.tsx#16FD]\n'
            'PUT 6:05:\n'
            '+\n'
            '+async function Panel() {}\n'
            'PUT 11:AE.=13:C5:\n'
            'PUT 25:D6:\n'
            '+      <ExceptionsClient />\n'
            '*** End Patch\n'
        )

    assert str(missing_body.value) == (
        'Malformed Hashline input at line 6: a PUT that ends with a colon needs + body rows. Write each new line as a '
        'row that starts with +. To delete lines, use CUT. To paste a register, write the PUT with no colon. '
        'Line 6: PUT 11:AE.=13:C5:'
    )


def test_overlapping_put_and_cut_name_both_statements(tmp_path: Path) -> None:
    async def run() -> None:
        source = tmp_path / 'worker.py'
        source.write_text(''.join(f'{line}\n' for line in build_lines(20)))
        workspace = NativeWorkspaceSession(root=tmp_path, edit_mode='hashline')
        section = await bind_section(workspace, 'worker.py', 'worker.py', 'PUT 3:hh.=8:hh:\n+merged\nCUT 4:hh.=5:hh\n')
        put, cut = re.findall(r'^(?:PUT|CUT) [^\s:]+:[0-9A-F]{2}\.=\d+:[0-9A-F]{2}', section, flags=re.MULTILINE)

        with pytest.raises(WorkspacePatchError) as overlap:
            await workspace.files.apply_hashline(
                HashlineEditRequest(input=f'*** Begin Patch\n{section}*** End Patch\n')
            )
        await workspace.close()

        assert str(overlap.value) == (
            f'Hashline statements overlap in worker.py: {put} covers lines 3-8, and {cut} covers lines 4-5. A line '
            'can change in one statement only. Merge the two statements into one, or drop one of them. A PUT range '
            'already deletes the lines that it replaces.'
        )
        assert source.read_text().splitlines() == build_lines(20)

    asyncio.run(run())
