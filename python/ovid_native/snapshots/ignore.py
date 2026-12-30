import glob
import os
import re
import sys
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple


class _OuterRule(NamedTuple):
    """A rule from outside the workspace. `lines` are the same rule with patterns that are relative to the workspace.

    `folders` tells which folders the rule matches: 0 is the workspace, 1 is the folder above it, and so on.
    """

    lines: tuple[str, ...]
    negated: bool = False
    folders: frozenset[int] = frozenset()


def read_outer_rules(workspace: Path) -> str:
    """Return the ignore rules that apply to the workspace from outside: of the user, and of the repository around it.

    Git reads the ignore files in the workspace itself. A rule that ignores the complete workspace does not apply,
    because then a snapshot of a project below an ignored folder would be empty.
    """
    folders = (workspace, *workspace.parents)
    top = next((folder for folder in folders if (folder / '.git').exists()), workspace)
    configuration = os.environ.get('XDG_CONFIG_HOME') or os.path.expanduser('~/.config')
    sources = [(Path(configuration) / 'git' / 'ignore', top), (_find_exclude_file(top), top)]
    outer = [folder for folder in reversed(workspace.parents) if folder.is_relative_to(top)]
    sources += [(folder / '.gitignore', folder) for folder in outer]

    # The last rule that matches decides, so the order is the order of Git from the weakest to the strongest source.
    rules = [rule for file, base in sources for rule in _parse(_read(file), workspace.relative_to(base).parts)]
    verdicts = {folder: not rule.negated for rule in rules for folder in rule.folders}
    is_ignored = any(verdicts.values())

    return ''.join(f'{line}\n' for rule in rules if not (is_ignored and rule.folders) for line in rule.lines)


def _find_exclude_file(top: Path) -> Path:
    git = top / '.git'
    if git.is_file():
        # A worktree has a file with the path of its Git folder, and shares `info` with the main repository.
        git = top / _read(git).removeprefix('gitdir:').strip()
        git /= _read(git / 'commondir').strip()

    return git / 'info' / 'exclude'


def _read(file: Path) -> str:
    try:
        return file.read_bytes().decode(errors='surrogateescape').removeprefix('\ufeff')
    except OSError:
        return ''


@lru_cache
def _parse(text: str, parts: tuple[str, ...]) -> tuple[_OuterRule, ...]:
    """Convert the lines of an ignore file. `parts` is the path from the folder of the patterns to the workspace."""
    if not parts:
        return (_OuterRule(lines=(text,)),)

    return tuple(_convert_rule(line, parts) for line in text.split('\n') if line.strip() and not line.startswith('#'))


def _convert_rule(line: str, parts: tuple[str, ...]) -> _OuterRule:
    pattern = re.sub(r'(?<!\\) +$', '', line.removesuffix('\r'))
    negated = pattern.startswith('!')
    pattern = pattern.removeprefix('!')
    body = pattern.removesuffix('/')
    segments = body.removeprefix('/').split('/') if '/' in body else ['**', body]

    start, end = '!/' if negated else '/', '/' if pattern.endswith('/') else ''
    lines: list[str] = []
    for count, segment in enumerate(segments, start=1):
        if _matches(segments[:count], parts):
            # `**` can also match folders in the workspace, so it stays in the rest of the pattern.
            rest = segments[count - 1 :] if segment == '**' else segments[count:]
            lines += [f'{start}{"/".join(rest)}{end}'] if rest else []
    folders = (above for above in range(len(parts)) if _matches(segments, parts[: len(parts) - above]))

    return _OuterRule(lines=tuple(lines), negated=negated, folders=frozenset(folders))


def _matches(segments: list[str], parts: tuple[str, ...]) -> bool:
    # `glob` knows no escaped characters, and writes a negated set as `[!`.
    pattern = re.sub(r'\\(.)', lambda found: f'[{found[1]}]' if found[1] in '*?[' else found[1], '/'.join(segments))
    expression = glob.translate(pattern.replace('[^', '[!'), recursive=True, include_hidden=True, seps='/')
    # The file systems of macOS and Windows do not see the case of a name, and Git follows them there.
    flags = re.IGNORECASE if sys.platform in ('darwin', 'win32') else 0

    return re.match(expression, '/'.join(parts), flags) is not None
