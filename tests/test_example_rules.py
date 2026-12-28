import ast
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from example_client import EXAMPLES


SOURCES = sorted((EXAMPLES / 'coding_agent').glob('*.py'))
PACKAGES = sys.stdlib_module_names | {'coding_agent', 'ovid_core', 'ovid_native', 'pydantic'}


def list_imports(tree: ast.Module) -> Iterator[str]:
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            yield from (f'{"." * node.level}{node.module or ""}.{alias.name}' for alias in node.names)


@pytest.mark.parametrize('source', SOURCES, ids=lambda source: source.name)
def test_example_uses_only_public_names_of_the_libraries(source: Path) -> None:
    tree = ast.parse(source.read_text(encoding='utf-8'))
    imported = list(list_imports(tree))
    private_members = [
        node.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute)
        and node.attr.startswith('_')
        and not (isinstance(node.value, ast.Name) and node.value.id == 'self')
    ]

    assert {name.partition('.')[0] for name in imported} <= PACKAGES
    assert not [name for name in imported if any(part.startswith('_') for part in name.split('.'))]
    assert not private_members


def test_example_stays_small(capsys: pytest.CaptureFixture[str]) -> None:
    counts: dict[str, tuple[int, int]] = {}
    for source in SOURCES:
        text = source.read_text(encoding='utf-8')
        lines = {
            number
            for number, line in enumerate(text.splitlines(), start=1)
            if line.strip() and not line.lstrip().startswith('#')
        }
        imports = {
            number
            for node in ast.parse(text).body
            if isinstance(node, ast.Import | ast.ImportFrom)
            for number in range(node.lineno, (node.end_lineno or node.lineno) + 1)
        }
        counts[source.name] = (len(lines - imports), len(imports))

    store = counts.pop('store.py')
    code, imports = (sum(column) for column in zip(*counts.values(), strict=True))
    with capsys.disabled():
        print(f'\ncoding_agent without the store: {code} lines of code and {imports} lines of imports')
        print('\n'.join(f'  {name}: {own} + {imported}' for name, (own, imported) in counts.items() if own))
        print(f'  store.py, not included: {store[0]} + {store[1]}')

    assert code <= 200
