import asyncio
from collections.abc import Awaitable, Callable
from pathlib import Path

from ovid_core.agents import AgentDefinition, AgentFactory, OvidAgent
from ovid_core.config.models import ModelConfig, OvidConfig
from ovid_core.messages import AgentMessage, ToolReturnPart
from ovid_core.redaction import SecretRedactor
from ovid_core.routing.models import ModelRef
from ovid_core.runtime import ConversationId, RunContext, RunId
from ovid_core.services import AgentServices
from ovid_core.testing import ScriptedModel
from ovid_core.tools import ToolExecutionContext

from ovid_native.workspace.service import NativeWorkspaceSession, create_workspace_binding


SECRET = 'q7Rz2LmX9vKc4TfB8nWd1HsY6gJp3EaU'


def build_context(
    conversation_id: ConversationId | None = None, *, script_call: bool = False, tool_call_id: str = 'call-1'
) -> ToolExecutionContext[None]:
    run = RunContext(deps=None, run_id=RunId.new(), conversation_id=conversation_id or ConversationId.new())
    return ToolExecutionContext(
        run=run,
        tool_call_id=tool_call_id,
        script_call=script_call,
        redactor=SecretRedactor((('key', SECRET),)),
    )


async def build_shell_agent(
    script: ScriptedModel, workspace: NativeWorkspaceSession, **fields: object
) -> OvidAgent[None, str]:
    """Build an agent for `workspace`. `fields` are fields of `AgentDefinition`."""
    config = OvidConfig(models={name: ModelConfig(provider='test', model='scripted') for name in ('main', 'child')})
    values = {'model': ModelRef(name='main'), 'redactor': SecretRedactor((('key', SECRET),)), **fields}
    definition = AgentDefinition[None, str](
        deps_type=type(None), output_type=str, services=AgentServices((create_workspace_binding(workspace),)), **values
    )
    return await AgentFactory(config=config, model_factory=script).build(definition)


def get_tool_returns(messages: tuple[AgentMessage, ...]) -> list[ToolReturnPart]:
    return [part for message in messages for part in message.parts if isinstance(part, ToolReturnPart)]


def run_in_workspace[Result](folder: Path, scenario: Callable[[NativeWorkspaceSession], Awaitable[Result]]) -> Result:
    async def run() -> Result:
        workspace = NativeWorkspaceSession(root=folder)
        try:
            return await scenario(workspace)
        finally:
            await workspace.close()

    return asyncio.run(run())
