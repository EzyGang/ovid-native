import os
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Literal

from ovid_core.tools.access import CallAccess, PathAccess, normalize_path_text


def describe_paths(paths: Iterable[str], kind: Literal['read', 'write', 'search']) -> CallAccess:
    """Describe a call of a file tool that reaches only `paths`, which keep the text of the call."""
    names = dict.fromkeys(map(normalize_path_text, paths))
    return CallAccess(complete=True, paths=tuple(PathAccess(path=name, kind=kind) for name in names))


def describe_search(patterns: Iterable[str]) -> CallAccess:
    """Describe a search in the paths and the globs of a call. A search without them reads the whole workspace."""
    roots = [get_literal_root(pattern.replace('\\', '/'), '*?[{') for pattern in patterns]
    return describe_paths(roots or ('.',), 'search')


def get_literal_root(pattern: str, special: str) -> str:
    """Return a pattern without `special` characters, or else the folder before the first one."""
    literal = re.split(f'[{re.escape(special)}]', pattern, maxsplit=1)[0]
    if literal == pattern:
        return pattern
    return literal[: literal.rfind('/') + 1] or '.'


def is_outside_path(path: str, root: Path | None) -> bool:
    """Tell whether an absolute path is not in `root`. The files provider keeps each relative path in the workspace."""
    text = path.replace('\\', '/')
    if not text.startswith('/') and not Path(text).is_absolute():
        return False
    return root is None or not Path(os.path.abspath(text)).is_relative_to(root)
