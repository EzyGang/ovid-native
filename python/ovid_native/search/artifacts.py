from collections.abc import Sequence
from pathlib import Path
from typing import Any

from ovid_core.artifacts import ArtifactStore, get_artifact_id
from ovid_core.tools.base import ToolExecutionContext

from ovid_native.search.errors import SearchPathError


async def find_artifact_files(
    artifacts: ArtifactStore | None,
    context: ToolExecutionContext[Any],
    entries: Sequence[str],
) -> dict[str, Path]:
    """An artifact file is outside the workspace, so a search cannot combine it with workspace paths or globs."""
    if artifacts is None:
        return {}

    files: dict[str, Path] = {}
    others: list[str] = []
    for entry in entries:
        artifact_id = get_artifact_id(entry)
        if artifact_id is None:
            others.append(entry)
            continue
        artifact = await artifacts.find_artifact(context.run.conversation_id, artifact_id)
        if artifact is None:
            raise SearchPathError(f'No artifact {entry} in this conversation.')
        files[entry] = artifact.path

    if files and others:
        raise SearchPathError(f'Search {", ".join(files)} without the workspace paths or globs {", ".join(others)}.')
    return files
