import asyncio
import os
import sys
from pathlib import Path

from ovid_core.agents import AgentFactory
from ovid_core.config import ModelConfig, OvidConfig
from ovid_core.server import serve

from document_assistant.assistant import build_app
from document_assistant.store import MessageStore
from ovid_native.workspace.service import NativeWorkspaceSession


if __name__ == '__main__':
    provider, model, folder = sys.argv[1:]
    app = asyncio.run(
        build_app(
            AgentFactory(config=OvidConfig(models={'main': ModelConfig(provider=provider, model=model)})),
            documents=NativeWorkspaceSession(root=Path(folder)),
            store=MessageStore(Path('document-assistant.db')),
            tokens=dict(entry.split(':', 1) for entry in os.environ['ASSISTANT_TOKENS'].split(',')),
        )
    )
    serve(app)
