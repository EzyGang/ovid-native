import logging
from functools import partial
from pathlib import Path

from ovid_core.capabilities import InstructionSource, PerRunInstructions
from ovid_core.runtime import RunContext

from ovid_native.discovery.git import read_git_facts
from ovid_native.discovery.instruction_files import (
    InstructionFilesRequest,
    load_instruction_files,
    render_instruction_files,
)
from ovid_native.discovery.models import DEVELOPMENT_DIRECTORY_EXCLUSIONS, NamedFileDiscoveryRequest


async def build_project_context(root: Path) -> tuple[InstructionSource[None], ...]:
    """Return the rules of the project, and a source that reads the state of its Git repository for each run."""
    nested = NamedFileDiscoveryRequest(filename='AGENTS.md', exclude_directories=DEVELOPMENT_DIRECTORY_EXCLUSIONS)
    found = await load_instruction_files(root, InstructionFilesRequest(folder_names=('CLAUDE.md',), nested=nested))
    for file in found.skipped:
        logging.warning(f'The agent does not know the rules in {file.path}: {file.reason}')

    return (*filter(None, (render_instruction_files(found),)), PerRunInstructions(partial(describe_repository, root)))


async def describe_repository(root: Path, _context: RunContext[None]) -> str | None:
    # Nobody asked the user about the project, so Git must start no program that the project configures.
    facts = await read_git_facts(root, trusted=False)
    if facts.root is None:
        return None

    status = ('Unknown. Its configuration can start programs.',) if facts.status_withheld else facts.status
    return '\n'.join(('Git status at the start of this run:', *status, 'Last commits:', *facts.recent_commits))
