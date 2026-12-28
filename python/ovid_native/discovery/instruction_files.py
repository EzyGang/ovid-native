import asyncio
import os
from pathlib import Path
from xml.sax.saxutils import quoteattr

from ovid_core.models import BaseModel

from ovid_native.discovery.models import NamedFileDiscoveryRequest, NamedFileDiscoveryResult, SkippedTextFile, TextFile
from ovid_native.discovery.operations import discover_named_files, find_ancestor_entry, read_text_files


class InstructionFilesRequest(BaseModel):
    """The names to look for. A name can have folders in it, for example `.github/copilot-instructions.md`.

    The files have this order: `first_files`, then `ancestor_names` from the outermost folder to the start folder, then
    `folder_names` of the start folder. The outermost folder is the nearest one that holds `root_marker`. Without such
    a folder it is `fallback_root`, and without that it is the start folder, because a folder above a project can
    belong to another user. `nested` finds more files below the start folder and does not read them.
    """

    first_files: tuple[Path, ...] = ()
    ancestor_names: tuple[str, ...] = ('AGENTS.md',)
    folder_names: tuple[str, ...] = ()
    nested: NamedFileDiscoveryRequest | None = None
    root_marker: str = '.git'
    fallback_root: Path | None = None
    max_bytes: int = 1_048_576


class InstructionFiles(BaseModel):
    """The files with text, the most specific one last. `nested_paths` are relative to the start folder."""

    files: tuple[TextFile, ...] = ()
    nested_paths: tuple[str, ...] = ()
    nested_complete: bool = True
    skipped: tuple[SkippedTextFile, ...] = ()


async def load_instruction_files(folder: Path, request: InstructionFilesRequest) -> InstructionFiles:
    """Read the instruction files for work in `folder`. Of files with the same text, only the last one stays."""
    folder = Path(os.path.abspath(folder))
    folders = await _list_ancestor_folders(folder, request)
    paths = dict.fromkeys(
        (
            *request.first_files,
            *(ancestor / name for ancestor in folders for name in request.ancestor_names),
            *(folder / name for name in request.folder_names),
        )
    )
    batch, nested = await asyncio.gather(
        read_text_files(tuple(paths), max_bytes=request.max_bytes), _find_nested_files(folder, request.nested)
    )

    last = {file.content: file.path for file in batch.files if file.content}
    return InstructionFiles(
        files=tuple(file for file in batch.files if last.get(file.content) == file.path),
        nested_paths=nested.paths,
        nested_complete=nested.completion == 'complete',
        skipped=batch.skipped,
    )


def render_instruction_files(
    found: InstructionFiles,
    *,
    files_tag: str = 'project-rules',
    files_text: str = 'Follow the rules in these files. A later file is more specific.',
    nested_tag: str = 'folder-rules',
    nested_text: str = 'These files have more rules for their folders. Read the file before you change its folder:',
    incomplete_text: str = 'The search stopped early, so more files can exist.',
) -> str:
    """Return the text for the model, or an empty text without files."""
    lines: list[str] = []
    if found.files:
        lines += (f'<{files_tag}>', files_text)
        for file in found.files:
            lines += (f'<file path={quoteattr(str(file.path))}>', file.content, '</file>')
        lines.append(f'</{files_tag}>')
    if found.nested_paths:
        lines += (f'<{nested_tag}>', nested_text, *(f'- {path}' for path in found.nested_paths))
        if not found.nested_complete:
            lines.append(f'- {incomplete_text}')
        lines.append(f'</{nested_tag}>')

    return '\n'.join(lines)


async def _list_ancestor_folders(folder: Path, request: InstructionFilesRequest) -> tuple[Path, ...]:
    root = await find_ancestor_entry(start=folder, name=request.root_marker) or request.fallback_root

    folders = (folder, *folder.parents)
    count = folders.index(root) + 1 if root in folders else 1
    return tuple(reversed(folders[:count]))


async def _find_nested_files(folder: Path, request: NamedFileDiscoveryRequest | None) -> NamedFileDiscoveryResult:
    if request is None:
        return NamedFileDiscoveryResult(paths=(), completion='complete')
    return await discover_named_files(root=folder, request=request)
