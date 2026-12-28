"""Serve the example agent with a model that answers with all user prompts of the conversation."""

import asyncio
import sys
from pathlib import Path

from ovid_core.config import ModelConfig, OvidConfig
from ovid_core.messages import AgentMessage, UserPromptPart
from ovid_core.testing import ScriptedModel

from coding_agent.server import serve


def list_prompts(messages: tuple[AgentMessage, ...]) -> str:
    return ' | '.join(
        str(part.content) for message in messages for part in message.parts if isinstance(part, UserPromptPart)
    )


if __name__ == '__main__':
    asyncio.run(
        serve(
            Path(sys.argv[1]),
            state=Path(sys.argv[2]),
            config=OvidConfig(models={'main': ModelConfig(provider='openai', model='scripted')}),
            model_factory=ScriptedModel(list_prompts),
        )
    )
