"""Read the guide "Build a coding agent" of Ovid Core, and give the files that a reader has after each step.

Ovid Core cannot import Ovid Native, so only the tests of Ovid Native can run the code of this guide.
The guide comes from the checkout of Ovid Core that `pyproject.toml` installs.
"""

import re
from dataclasses import dataclass, field
from pathlib import Path

import ovid_core


GUIDE = Path(ovid_core.__file__).parents[2] / 'docs/content/guides/build-a-coding-agent.md'
REPOSITORY = Path(__file__).parents[1]


@dataclass
class GuideReader:
    files: dict[str, str] = field(default_factory=dict)

    def apply_step(self, text: str) -> None:
        for block in re.finditer(r'^```(\w+)(?: title="([^"]+)")?\n(.*?)^```$', text, re.M | re.S):
            language, title, body = block.groups()
            if language == 'bash':
                self._run_file_commands(body)
            elif language == 'python':
                assert title not in self.files, f'The guide has two new files with the name {title}'
                self.files[title] = body
            else:
                assert language == 'diff', f'No test runs the block {block[0]}'
                self.files[title] = apply_diff(self.files[title], body)

    def _run_file_commands(self, commands: str) -> None:
        """Take a downloaded file from this repository, because the address has the last released one."""
        for name in re.findall(r'^touch (\S+)$', commands, re.M):
            self.files[name] = ''
        for name in re.findall(r'^rm (\S+)$', commands, re.M):
            del self.files[name]
        for name, source in re.findall(r'^curl -fo (\S+) \S+/ovid-native/main/(\S+)$', commands, re.M):
            self.files[name] = (REPOSITORY / source).read_text(encoding='utf-8')


def apply_diff(text: str, diff: str) -> str:
    text = f'\n{text}'
    for hunk in re.split(r'^@@\n', diff, flags=re.M):
        # An editor can remove the space of an empty line.
        lines = [(' ', line) if line == '\n' else (line[0], line[1:]) for line in hunk.splitlines(keepends=True)]
        old, new = (''.join(line for sign, line in lines if sign != other) for other in '+-')
        assert text.count(f'\n{old}') == 1, f'The place of this change is not clear:\n{hunk}'
        text = text.replace(f'\n{old}', f'\n{new}')
    return text[1:]


def write_step(number: int, folder: Path) -> None:
    """Write the files that the reader has after this step."""
    build, _, _ = GUIDE.read_text(encoding='utf-8').partition('\n## What a product still needs')
    start, *steps = re.split(r'^## (?=\d+\. )', build, flags=re.M)
    assert [int(step.partition('.')[0]) for step in steps] == list(range(1, 13))

    reader = GuideReader()
    for step in (start, *steps[:number]):
        reader.apply_step(step)
    for name, text in reader.files.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')
