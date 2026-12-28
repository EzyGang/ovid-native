import logging
from pathlib import Path

from ovid_core.capabilities import InstructionSource, PerRunInstructions
from ovid_core.runtime import RunContext

from ovid_native.discovery.git import read_git_facts, render_git_facts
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

    async def describe_repository(_context: RunContext[None]) -> str:
        # Nobody asked the user about the project, so Git must start no program that the project configures.
        return render_git_facts(await read_git_facts(root, trusted=False))

    return (render_instruction_files(found), PerRunInstructions(describe_repository))
