"""Serve the example agent with a model that answers with all user prompts of the conversation."""

import asyncio
import sys
from pathlib import Path

from example_client import CONFIG
from ovid_core.messages import AgentMessage, UserPromptPart
from ovid_core.testing import ScriptedModel

from coding_agent.server import serve


def list_prompts(messages: tuple[AgentMessage, ...]) -> str:
    return ' | '.join(
        str(part.content) for message in messages for part in message.parts if isinstance(part, UserPromptPart)
    )


if __name__ == '__main__':
    asyncio.run(
        serve(Path(sys.argv[1]), state=Path(sys.argv[2]), config=CONFIG, model_factory=ScriptedModel(list_prompts))
    )
