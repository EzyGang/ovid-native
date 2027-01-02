import os
import sys
from contextlib import AbstractAsyncContextManager
from functools import partial
from pathlib import Path

from ovid_core.config import ModelConfig, OvidConfig
from ovid_core.permissions import ApprovalMode
from ovid_core.testing import ScriptedModel, StdioClient, open_stdio_client, open_stdio_process

from coding_agent.server import serve


EXAMPLES = Path(__file__).parents[1] / 'examples'
CONFIG = OvidConfig(models={name: ModelConfig(provider='openai', model='scripted') for name in ('main', 'explorer')})
EDIT = '*** Begin Patch\n*** Update File: app.py\n@@\n-limit = 1\n+limit = 2\n*** End Patch'


def open_client(
    tmp_path: Path, model: ScriptedModel, mode: ApprovalMode = 'ask'
) -> AbstractAsyncContextManager[StdioClient]:
    """Serve the project `tmp_path/project` in this process."""
    return open_stdio_client(
        partial(serve, tmp_path / 'project', state=tmp_path / 'state', config=CONFIG, mode=mode, model_factory=model)
    )


def open_process(*arguments: str | Path) -> AbstractAsyncContextManager[StdioClient]:
    """Start a Python process that can import the example."""
    environment = {**os.environ, 'PYTHONPATH': str(EXAMPLES)}
    return open_stdio_process(sys.executable, *arguments, environment=environment)
